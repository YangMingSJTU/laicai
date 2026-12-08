"""Bounded official 510300 reported-profile collection, not live fund values."""

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from pydantic import ValidationError
from pypdf import PdfReader, apply_configuration

from laicai.market.profile_contract import (
    DOCUMENT_PATTERN,
    ZONE,
    FundProfileBatch,
    ProfileReport,
)
from laicai.market.providers.sse_distributions import (
    LIST_URL,
    MAX_PAGES,
    REFERER,
    START,
    DisclosureRejected,
    _NoRedirect,
    listing_url,
    parse_listing,
)

MAX_BYTES = 4 * 1024 * 1024
TOTAL_SECONDS = 45
MAX_TEXT = 300_000
FULL_NAME = "华泰柏瑞沪深300交易型开放式指数证券投资基金"
TITLE = FULL_NAME + "2026年中期报告"


class ProfileCollectionRejected(ValueError):
    pass


def _remaining(deadline):
    value = deadline - time.monotonic()
    if value <= 0:
        raise ProfileCollectionRejected("PROFILE_TIMEOUT")
    return min(10, value)


def download(url, *, deadline):
    if not (url.startswith(LIST_URL + "?") or DOCUMENT_PATTERN.fullmatch(url)):
        raise ProfileCollectionRejected("PROFILE_URL_REJECTED")
    try:
        request = Request(
            url, headers={"Referer": REFERER, "User-Agent": "laicai-local-research/0.1"}
        )
        with build_opener(ProxyHandler({}), _NoRedirect()).open(
            request, timeout=_remaining(deadline)
        ) as response:
            if response.status != 200 or response.geturl() != url:
                raise ProfileCollectionRejected("PROFILE_RESPONSE_REJECTED")
            chunks, size = [], 0
            while True:
                _remaining(deadline)
                chunk = response.read(65_536)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ProfileCollectionRejected("PROFILE_RESPONSE_TOO_LARGE")
                chunks.append(chunk)
            return b"".join(chunks)
    except DisclosureRejected:
        raise ProfileCollectionRejected("PROFILE_REDIRECT_REJECTED") from None
    except (URLError, OSError, TimeoutError):
        raise ProfileCollectionRejected("PROFILE_NETWORK_UNAVAILABLE") from None


def extract_pdf(raw):
    """Runs only inside the single hard-time-bounded collection child."""
    if not raw.startswith(b"%PDF-") or len(raw) > MAX_BYTES:
        raise ProfileCollectionRejected("PROFILE_PDF_UNSUPPORTED")
    try:
        with apply_configuration(
            maximum_declared_stream_length=4 * 1024 * 1024,
            array_based_stream_maximum_output_length=4 * 1024 * 1024,
            zlib_maximum_output_length=4 * 1024 * 1024,
            lzw_maximum_output_length=4 * 1024 * 1024,
            run_length_maximum_output_length=4 * 1024 * 1024,
            brotli_maximum_output_length=4 * 1024 * 1024,
            stream_decoding_work_maximum_length=16 * 1024 * 1024,
            page_tree_maximum_entries=512,
            page_tree_maximum_depth=12,
            jbig2dec_binary=None,
        ):
            reader = PdfReader(io.BytesIO(raw), strict=True)
            if reader.is_encrypted or not 1 <= len(reader.pages) <= 100:
                raise ValueError
            result, size = [], 0
            for page in reader.pages:
                contents = page.get_contents()
                if contents is not None and len(contents.get_data()) > 4 * 1024 * 1024:
                    raise ValueError
                value = page.extract_text()
                if not value or len(value) > 20_000:
                    raise ValueError
                size += len(value)
                if size > MAX_TEXT:
                    raise ValueError
                result.append(value)
            return tuple(result)
    except Exception:
        raise ProfileCollectionRejected("PROFILE_PDF_UNSUPPORTED") from None


def parse_document(pages, *, url, document_sha256, announced_on, received_at):
    """Known H1 template only; different reports or ambiguous values fail closed."""
    try:
        if not isinstance(pages, (tuple, list)) or not 6 <= len(pages) <= 100:
            raise ValueError
        if any(not isinstance(page, str) or len(page) > 20_000 for page in pages):
            raise ValueError
        normalized = tuple(re.sub(r"\s+", "", unicodedata.normalize("NFKC", p)) for p in pages)
        text = "\n".join(normalized)
        if len(text) > MAX_TEXT or TITLE not in normalized[0]:
            raise ValueError

        def one(pattern, source=text):
            matches = re.findall(pattern, source)
            if len(matches) != 1:
                raise ValueError
            return matches[0]

        def day(label, source):
            parts = one(label + r":?(\d{4})年(\d{1,2})月(\d{1,2})日", source)
            return date(*(int(value) for value in parts))

        if day("送出日期", normalized[0]) != announced_on:
            raise ValueError
        if (
            "本报告期自2026年1月1日起至2026年6月30日止" not in normalized[1]
            or "本报告中财务资料未经审计" not in normalized[1]
        ):
            raise ValueError
        basic = one(r"2\.1基金基本情况(基金名称.*?)2\.2基金产品说明", text)
        product = one(r"2\.2基金产品说明(投资目标.*?)2\.3基金管理人和基金托管人", text)
        if one(r"基金主代码(\d{6})", basic) != "510300":
            raise ValueError
        if one(r"基金名称(.*?)基金简称", basic) != FULL_NAME:
            raise ValueError
        manager = one(r"基金管理人(.*?)基金托管人", basic)
        custodian = one(r"基金托管人(.*?)报告期末基金份额总额", basic)
        number = r"(?:[1-9]\d{0,2}(?:,\d{3})+|[1-9]\d*|0)\.\d+"
        total_units = Decimal(
            one(r"报告期末基金份额总额(" + number + r")份", basic).replace(",", "")
        )
        section = one(
            r"§3主要财务指标和基金净值表现(3\.1主要会计数据和财务指标.*?)3\.1\.3累计期末指标",
            text,
        )
        if section.count("金额单位:人民币元") != 1:
            raise ValueError
        financial = one(r"3\.1\.2期末数据和指标(.*)", section)
        if (
            "报告期末(2026年6月30日)" not in financial
            or financial.count("期末基金资产净值") != 1
            or financial.count("期末基金份额净值") != 1
        ):
            raise ValueError
        net_assets = Decimal(
            one(r"期末基金资产净值(" + number + r")期末基金份额净值", financial).replace(",", "")
        )
        nav = Decimal(one(r"期末基金份额净值(\d+\.\d+)$", financial))
        # Reporting NAV is rounded to four decimals; this checks source coherence,
        # never derives an account NAV or overwrites the source figure.
        if abs(net_assets / total_units - nav) > Decimal("0.00005"):
            raise ValueError
        management = (
            Decimal(one(r"管理人报酬按前一日基金资产净值(\d+(?:\.\d+)?)%的年费率计提")) / 100
        )
        custody = Decimal(one(r"的托管费按前一日基金资产净值(\d+(?:\.\d+)?)%的年费率计提")) / 100
        used = tuple(
            index + 1
            for index, page in enumerate(normalized)
            if any(
                label in page
                for label in (
                    "2.1基金基本情况",
                    "3.1.2期末数据和指标",
                    "管理人报酬按",
                    "的托管费按",
                )
            )
            and not re.search(r"2\.1基金基本情况\.{3,}", page)
        )
        return FundProfileBatch(
            report=ProfileReport(
                title=TITLE,
                period_start=date(2026, 1, 1),
                period_end=date(2026, 6, 30),
                announced_on=announced_on,
                received_at=received_at,
                document_url=url,
                document_sha256=document_sha256,
                evidence_pages=used,
            ),
            full_name=FULL_NAME,
            manager=manager,
            custodian=custodian,
            benchmark=one(r"业绩比较基准(.*?)风险收益特征", product),
            inception_date=day("基金合同生效日", basic),
            listing_date=day("上市日期", basic),
            net_assets_cny=net_assets,
            total_units=total_units,
            unit_nav_cny=nav,
            management_fee_annual_rate=management,
            custody_fee_annual_rate=custody,
        )
    except (ValueError, TypeError, ArithmeticError, ValidationError):
        raise ProfileCollectionRejected("PROFILE_TEMPLATE_UNSUPPORTED") from None


def collect(*, clock=lambda: datetime.now(UTC), fetch=download, extractor=extract_pdf):
    started = clock()
    if started.utcoffset() is None or started.astimezone(ZONE).year != 2026:
        raise ProfileCollectionRejected("PROFILE_REVIEW_PERIOD_EXPIRED")
    end = started.astimezone(ZONE).date() - timedelta(days=1)
    if end < START:
        raise ProfileCollectionRejected("PROFILE_RANGE_NOT_AVAILABLE")
    deadline = time.monotonic() + TOTAL_SECONDS
    rows, total, first = [], None, None
    try:
        for page in range(1, MAX_PAGES + 1):
            part, total, count = parse_listing(
                fetch(listing_url(START, end, page), deadline=deadline),
                start=START,
                end=end,
                page=page,
                expected_total=total,
            )
            first = part if first is None else first
            rows.extend(part)
            if page == count:
                break
        if (
            len(rows) != total
            or len({row["URL"] for row in rows}) != len(rows)
            or [row["SSEDATE"] for row in rows]
            != sorted((row["SSEDATE"] for row in rows), reverse=True)
        ):
            raise ProfileCollectionRejected("PROFILE_LISTING_CHANGED")
        # All rows already have this exact security code. Do not prefilter by
        # the long fund name: a newer abbreviated/revised report must not make
        # us silently fall back to an older supported title.
        candidates = [row for row in rows if "报告" in row["TITLE"]]
        if not candidates:
            raise ProfileCollectionRejected("PROFILE_REPORT_NOT_FOUND")
        row = candidates[0]
        if sum(item["SSEDATE"] == row["SSEDATE"] for item in candidates) != 1:
            raise ProfileCollectionRejected("PROFILE_REPORT_AMBIGUOUS")
        # Never ignore a newer unsupported/revised report and call old H1 current.
        if re.sub(r"\s+", "", row["TITLE"]) != TITLE:
            raise ProfileCollectionRejected("PROFILE_TEMPLATE_UNSUPPORTED")
        url = "https://www.sse.com.cn" + row["URL"]
        if not DOCUMENT_PATTERN.fullmatch(url):
            raise ProfileCollectionRejected("PROFILE_URL_REJECTED")
        raw = fetch(url, deadline=deadline)
        batch = parse_document(
            extractor(raw),
            url=url,
            document_sha256=hashlib.sha256(raw).hexdigest(),
            announced_on=date.fromisoformat(row["SSEDATE"]),
            received_at=clock(),
        )
        checked, _, _ = parse_listing(
            fetch(listing_url(START, end, 1), deadline=deadline),
            start=START,
            end=end,
            page=1,
            expected_total=total,
        )
        if checked != first:
            raise ProfileCollectionRejected("PROFILE_LISTING_CHANGED")
        _remaining(deadline)
        if clock() < started:
            raise ProfileCollectionRejected("PROFILE_CLOCK_REGRESSED")
        return batch
    except DisclosureRejected:
        raise ProfileCollectionRejected("PROFILE_LISTING_INVALID") from None


def collect_bounded():
    env = {
        key: value
        for key, value in os.environ.items()
        if key.lower() in {"systemroot", "windir", "temp", "tmp", "lang", "lc_all"}
    }
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-X",
                "utf8",
                str(Path(__file__).with_name("_sse_profiles_child.py")),
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=TOTAL_SECONDS + 5,
            env=env,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if len(result.stdout) > 32_000:
            raise ValueError
        if result.returncode:
            value = json.loads(result.stdout)
            code = value.get("error") if isinstance(value, dict) else None
            if isinstance(code, str) and re.fullmatch(r"PROFILE_[A-Z_]{1,80}", code):
                raise ProfileCollectionRejected(code)
            raise ValueError
        return FundProfileBatch.model_validate_json(result.stdout)
    except subprocess.TimeoutExpired:
        raise ProfileCollectionRejected("PROFILE_TIMEOUT") from None
    except (OSError, ValueError, TypeError, ValidationError) as error:
        if isinstance(error, ProfileCollectionRejected):
            raise
        raise ProfileCollectionRejected("PROFILE_COLLECTION_FAILED") from None
