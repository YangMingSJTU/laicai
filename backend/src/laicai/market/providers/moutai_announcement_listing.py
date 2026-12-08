"""Pure fixed-issuer directory enumeration, never economic coverage or source IO."""

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from hashlib import sha256
from html.parser import HTMLParser
from typing import Literal
from zoneinfo import ZoneInfo

from laicai.market.stock_cash_notice_contract import received_instant

ORIGIN = "https://www.moutaichina.com"
DIRECTORY = "/mtgf/tzzgx/gsgg/"
MODULE_ID = "d3f80281d91e4ca09af0acfdd6fba4f4"
PAGE_ID = "8a51d0c91f574816b3500fbb636f283a"
STATIC_PAGES = 5
MAX_HTML_BYTES = 128 * 1024
MAX_PAGES = 40
MAX_ROWS = 600
PAGE_SIZE = 15
_ZONE = ZoneInfo("Asia/Shanghai")
_PAGE_URL = re.compile(
    re.escape(ORIGIN + DIRECTORY) + r"(?:index\.html|d3f80281-([1-9][0-9]?)\.html)\Z"
)
_CMS_PAGE_URL = re.compile(
    re.escape(ORIGIN + "/eportal/ui?pageId=" + PAGE_ID)
    + r"&currentPage=([1-9][0-9]?)"
    + re.escape("&moduleId=" + MODULE_ID + "&staticRequest=yes")
    + r"\Z"
)
_PDF_URL = re.compile(
    re.escape(ORIGIN) + r"/mtgf/articleFileDir/([0-9]{4}-[0-9]{2})/([0-9]{2})/([0-9a-f]{32})\.pdf\Z"
)
_ATTACH_URL = re.compile(
    re.escape(ORIGIN) + r"/eportal/attachDir/mtgf/([0-9]{4})/([0-9]{2})/([0-9]{19})\.pdf\Z"
)
_FILE_URL = re.compile(
    re.escape(ORIGIN)
    + r"/eportal/fileDir/maotaigf/resource/cms/article/408428/([1-9][0-9]{5})/([0-9]{19})\.pdf\Z"
)
_PDF_PATH_PREFIXES = (
    "/mtgf/articleFileDir/",
    "/eportal/attachDir/mtgf/",
    "/eportal/fileDir/maotaigf/resource/cms/article/",
)
_CMS = re.compile(
    r"mtgf,([0-9a-f]{32}|[1-9][0-9]{5}),"
    r"([0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2})\Z"
)
_VOID = frozenset("area base br col embed hr img input link meta param source track wbr".split())
_CODES = frozenset({"INPUT", "SOURCE", "TIME", "HTML", "ROW", "PAGINATION", "ENUMERATION"})


class ListingRejected(ValueError):
    """Static diagnostics; input HTML and arbitrary exception text never escape."""

    def __init__(self, category="INPUT"):
        selected = category if type(category) is str and category in _CODES else "INPUT"
        self.code = "MOUTAI_LISTING_" + selected + "_INVALID"
        super().__init__(self.code)


def canonical_listing_url(page: int) -> str:
    """Use the issuer's observed static-first-five/CMS-later navigation only."""
    if type(page) is not int or not 1 <= page <= MAX_PAGES:
        raise ListingRejected("SOURCE")
    if page <= STATIC_PAGES:
        return ORIGIN + DIRECTORY + ("index.html" if page == 1 else f"d3f80281-{page}.html")
    return (
        ORIGIN
        + "/eportal/ui?pageId="
        + PAGE_ID
        + f"&currentPage={page}&moduleId={MODULE_ID}&staticRequest=yes"
    )


@dataclass(frozen=True)
class AnnouncementRow:
    article_id: str
    document_url: str
    title: str
    body_title: str
    published_on: date
    cms_uploaded_local: str


@dataclass(frozen=True)
class ListingPage:
    source_url: str
    page: int
    total_records: int
    total_pages: int
    page_size: int
    rows: tuple[AnnouncementRow, ...]
    raw_sha256: str
    raw_size: int
    received_at: str


@dataclass(frozen=True)
class ListingEnumeration:
    total_records: int
    total_pages: int
    rows: tuple[AnnouncementRow, ...]
    round_one: tuple[ListingPage, ...]
    round_two: tuple[ListingPage, ...]
    enumeration_status: Literal["two_stable_rounds"] = "two_stable_rounds"


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str | None]
    children: list = field(default_factory=list)


class _Document(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = _Node("document", {})
        self.stack = [self.root]
        self.nodes = 0

    def _count(self):
        self.nodes += 1
        if self.nodes > 5000:
            raise ListingRejected("HTML")

    def handle_starttag(self, tag, attrs):
        self._count()
        if len({key for key, _value in attrs}) != len(attrs) or any(
            len(key) > 2048 or (value is not None and len(value) > 2048) for key, value in attrs
        ):
            raise ListingRejected("HTML")
        node = _Node(tag, dict(attrs))
        self.stack[-1].children.append(node)
        if tag not in _VOID:
            if len(self.stack) > 64:
                raise ListingRejected("HTML")
            self.stack.append(node)

    def handle_endtag(self, tag):
        if len(self.stack) <= 1 or self.stack[-1].tag != tag:
            raise ListingRejected("HTML")
        self.stack.pop()

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in _VOID:
            self.handle_endtag(tag)

    def handle_data(self, data):
        self._count()
        self.stack[-1].children.append(data)

    def handle_comment(self, data):
        self._count()


def _elements(node):
    return [child for child in node.children if type(child) is _Node]


def _walk(node):
    for child in _elements(node):
        yield child
        yield from _walk(child)


def _text(node):
    return "".join(_text(child) if type(child) is _Node else child for child in node.children)


def _class(node, name):
    return name in (node.attrs.get("class") or "").split()


def _one(nodes, category="HTML"):
    if len(nodes) != 1:
        raise ListingRejected(category)
    return nodes[0]


def _day(value):
    if type(value) is date:
        return value
    if type(value) is not str or re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
        raise ListingRejected("TIME")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ListingRejected("TIME") from None


def _receipt(value):
    try:
        received_instant(value)
    except (ValueError, TypeError, OverflowError):
        raise ListingRejected("TIME") from None
    return value  # Preserve all original seven fractional digits and UTC spelling.


def _receipt_key(value):
    """UTC fields plus an exact 100ns integer, never a truncated datetime or float."""
    value = _receipt(value)
    stamp = value[:-1] if value.endswith("Z") else value[:-6]
    whole, _separator, fraction = stamp.partition(".")
    return (*map(int, re.split("[-T:]", whole)), int(fraction.ljust(7, "0")))


def _source_page(source_url):
    match = _PAGE_URL.fullmatch(source_url) if type(source_url) is str else None
    if match is not None and int(match[1] or 1) <= MAX_PAGES:
        return int(match[1] or 1)
    match = _CMS_PAGE_URL.fullmatch(source_url) if type(source_url) is str else None
    if match is not None and STATIC_PAGES < int(match[1]) <= MAX_PAGES:
        return int(match[1])
    raise ListingRejected("SOURCE")


def _title(value):
    if type(value) is not str or not 1 <= len(value) <= 300:
        raise ListingRejected("ROW")
    result = " ".join(value.split())
    if not result or any(ord(char) < 32 for char in result):
        raise ListingRejected("ROW")
    return result


def _validate_row(row):
    if type(row) is not AnnouncementRow:
        raise ListingRejected("ROW")
    if (
        type(row.article_id) is not str
        or re.fullmatch(r"(?:[0-9a-f]{32}|[1-9][0-9]{5})", row.article_id) is None
    ):
        raise ListingRejected("ROW")
    match = _PDF_URL.fullmatch(row.document_url) if type(row.document_url) is str else None
    attachment = _ATTACH_URL.fullmatch(row.document_url) if type(row.document_url) is str else None
    file_record = _FILE_URL.fullmatch(row.document_url) if type(row.document_url) is str else None
    if match is not None:
        if row.article_id != match[3]:
            raise ListingRejected("ROW")
        _day(match[1] + "-" + match[2])
    elif attachment is not None:
        # The attachment's numeric filename is not the independent CMS ID or a
        # public/implementation clock. Validate only its observed calendar shape.
        year, month, filename = attachment.groups()
        if len(row.article_id) != 32 or year + month != filename[:6]:
            raise ListingRejected("ROW")
        _day(filename[:4] + "-" + filename[4:6] + "-" + filename[6:8])
    elif file_record is not None:
        identity, filename = file_record.groups()
        if row.article_id != identity:
            raise ListingRejected("ROW")
        _day(filename[:4] + "-" + filename[4:6] + "-" + filename[6:8])
    else:
        raise ListingRejected("ROW")
    if (
        _title(row.title) != row.title
        or type(row.body_title) is not str
        or row.body_title != row.title
    ):
        raise ListingRejected("ROW")
    if type(row.published_on) is not date:
        raise ListingRejected("ROW")
    if (
        type(row.cms_uploaded_local) is not str
        or re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}", row.cms_uploaded_local
        )
        is None
    ):
        raise ListingRejected("TIME")
    try:
        datetime.fromisoformat(row.cms_uploaded_local)
    except ValueError:
        raise ListingRejected("TIME") from None


def _parse_row(node):
    children = _elements(node)
    if (
        node.tag != "li"
        or not _class(node, "clearfix")
        or [n.tag for n in children] != ["a", "span"]
    ):
        raise ListingRejected("ROW")
    anchor, stamp = children
    if (
        _elements(anchor)
        or _elements(stamp)
        or any(type(child) is str and child.strip() for child in node.children)
    ):
        raise ListingRejected("ROW")
    cms = anchor.attrs.get("aisite-article-file")
    match = _CMS.fullmatch(cms) if type(cms) is str else None
    href = anchor.attrs.get("href")
    if match is None or type(href) is not str or not href.startswith(_PDF_PATH_PREFIXES):
        raise ListingRejected("ROW")
    result = AnnouncementRow(
        match[1],
        ORIGIN + href,
        _title(anchor.attrs.get("title")),
        _title(_text(anchor)),
        _day(_text(stamp).strip()),
        match[2],
    )
    _validate_row(result)
    return result


def _validate_page(page):
    if type(page) is not ListingPage or any(
        type(value) is not int
        for value in (
            page.page,
            page.total_records,
            page.total_pages,
            page.page_size,
            page.raw_size,
        )
    ):
        raise ListingRejected("PAGINATION")
    if (
        not 1 <= page.total_records <= MAX_ROWS
        or page.page_size != PAGE_SIZE
        or page.total_pages != (page.total_records + PAGE_SIZE - 1) // PAGE_SIZE
        or not 1 <= page.page <= page.total_pages <= MAX_PAGES
        or _source_page(page.source_url) != page.page
        or not 1 <= page.raw_size <= MAX_HTML_BYTES
    ):
        raise ListingRejected("PAGINATION")
    _receipt(page.received_at)
    try:
        received_day = received_instant(page.received_at).astimezone(_ZONE).date()
    except (ValueError, OverflowError):
        raise ListingRejected("TIME") from None
    if type(page.raw_sha256) is not str or re.fullmatch(r"[0-9a-f]{64}", page.raw_sha256) is None:
        raise ListingRejected("INPUT")
    count = min(PAGE_SIZE, page.total_records - (page.page - 1) * PAGE_SIZE)
    if type(page.rows) is not tuple or len(page.rows) != count:
        raise ListingRejected("PAGINATION")
    for row in page.rows:
        _validate_row(row)
        if row.published_on > received_day:
            raise ListingRejected("TIME")
    if any(
        left.published_on < right.published_on
        for left, right in zip(page.rows, page.rows[1:], strict=False)
    ):
        raise ListingRejected("ROW")
    if (
        len({row.article_id for row in page.rows}) != count
        or len({row.document_url for row in page.rows}) != count
    ):
        raise ListingRejected("ROW")


def parse_listing_page(
    raw_html: bytes, *, source_url: str, expected_page: int, received_at: str
) -> ListingPage:
    """Parse only the observed fixed 600519 directory, without reads or clock invention.

    published_on is the displayed date; cms_uploaded_local is an unrelated raw CMS
    clock with no admitted UTC timezone or public-availability meaning. received_at
    remains the caller's original receipt, not source authentication or available_at.
    """
    if type(raw_html) is not bytes or not 1 <= len(raw_html) <= MAX_HTML_BYTES:
        raise ListingRejected()
    if type(expected_page) is not int or not 1 <= expected_page <= MAX_PAGES:
        raise ListingRejected("PAGINATION")
    if _source_page(source_url) != expected_page:
        raise ListingRejected("SOURCE")
    _receipt(received_at)
    try:
        text = raw_html.decode("utf-8", errors="strict")
    except UnicodeError:
        raise ListingRejected() from None
    if "\x00" in text:
        raise ListingRejected()
    parser = _Document()
    parser.feed(text)
    parser.close()
    if len(parser.stack) != 1:
        raise ListingRejected("HTML")
    nodes = list(_walk(parser.root))
    root = _one(
        [
            n
            for n in nodes
            if n.tag == "div" and _class(n, "conW2") and n.attrs.get("opentype") == "page"
        ]
    )
    listing = _one([n for n in nodes if n.tag == "div" and _class(n, "newsListgg")])
    if listing not in _elements(root):
        raise ListingRejected("HTML")
    unordered = _one([n for n in _walk(listing) if n.tag == "ul"])
    if unordered not in _elements(listing) or any(
        type(child) is str and child.strip() for child in unordered.children
    ):
        raise ListingRejected("HTML")
    admitted_nodes = {id(node) for node in _walk(unordered)}
    for node in _walk(listing):
        href = node.attrs.get("href")
        announcement = (node.tag == "li" and _class(node, "clearfix")) or (
            node.tag == "a"
            and (
                "aisite-article-file" in node.attrs
                or "istitle" in node.attrs
                or (
                    type(href) is str
                    and href.startswith(
                        _PDF_PATH_PREFIXES + tuple(ORIGIN + path for path in _PDF_PATH_PREFIXES)
                    )
                )
            )
        )
        if announcement and id(node) not in admitted_nodes:
            raise ListingRejected("ROW")
    rows = tuple(_parse_row(n) for n in _elements(unordered))
    footer = _one([n for n in _elements(listing) if _class(n, "mt_fye")], "PAGINATION")
    summaries = [n for n in _elements(footer) if _class(n, "mt_page")]
    if len(summaries) != 2:
        raise ListingRejected("PAGINATION")
    summary = re.fullmatch(
        r"共([1-9][0-9]{0,2})条记录第([1-9][0-9]?)/([1-9][0-9]?)页",
        "".join(_text(summaries[0]).split()),
    )
    if summary is None:
        raise ListingRejected("PAGINATION")
    total, current, pages = map(int, summary.groups())
    wrap = _one([n for n in _elements(footer) if _class(n, "mt_wrap")], "PAGINATION")
    size = _one([n for n in _elements(wrap) if n.tag == "b"], "PAGINATION")
    selected = _one([n for n in _elements(wrap) if _class(n, "NormalRed")], "PAGINATION")
    jump = _one(
        [
            n
            for n in _elements(summaries[1])
            if n.tag == "input" and _class(n, "easysite-page-text")
        ],
        "PAGINATION",
    )
    hidden = _one(
        [
            n
            for n in _elements(listing)
            if n.tag == "input" and n.attrs.get("name") == "article_paging_list_hidden"
        ],
        "PAGINATION",
    )
    if (
        _text(size).strip() != "15条/页"
        or _text(selected).strip() != str(current)
        or jump.attrs.get("value") != str(current)
        or current != expected_page
        or hidden.attrs.get("type") != "hidden"
        or hidden.attrs.get("totalpage") != str(pages)
        or hidden.attrs.get("moduleid") != MODULE_ID
        or hidden.attrs.get("modulekey") != MODULE_ID
    ):
        raise ListingRejected("PAGINATION")
    result = ListingPage(
        source_url,
        current,
        total,
        pages,
        PAGE_SIZE,
        rows,
        sha256(raw_html).hexdigest(),
        len(raw_html),
        received_at,
    )
    _validate_page(result)
    return result


def _round(values):
    if type(values) not in (tuple, list) or not 1 <= len(values) <= MAX_PAGES:
        raise ListingRejected("ENUMERATION")
    pages = tuple(values)
    previous_receipt = None
    for index, page in enumerate(pages, 1):
        _validate_page(page)
        receipt_key = _receipt_key(page.received_at)
        if previous_receipt is not None and receipt_key < previous_receipt:
            raise ListingRejected("ENUMERATION")
        previous_receipt = receipt_key
        if page.page != index or (page.total_records, page.total_pages) != (
            pages[0].total_records,
            len(pages),
        ):
            raise ListingRejected("ENUMERATION")
    rows = tuple(row for page in pages for row in page.rows)
    if (
        len(rows) != pages[0].total_records
        or len({row.article_id for row in rows}) != len(rows)
        or len({row.document_url for row in rows}) != len(rows)
        or any(
            left.published_on < right.published_on
            for left, right in zip(rows, rows[1:], strict=False)
        )
    ):
        raise ListingRejected("ENUMERATION")
    return pages, rows


def validate_two_rounds(round_one, round_two) -> ListingEnumeration:
    """Prove only two complete, semantically stable traversals of this fixed directory.

    Page bytes/receipts remain separate; this is not issuer authentication, economic
    history completeness, implementation/payment admission, conversions or TTM permission.
    Receipts are nondecreasing within each traversal; the second starts strictly after
    the first finishes, comparing all original seven fractional digits across UTC spellings.
    """
    first, rows = _round(round_one)
    second, second_rows = _round(round_two)
    if _receipt_key(second[0].received_at) <= _receipt_key(first[-1].received_at):
        raise ListingRejected("ENUMERATION")
    if rows != second_rows or (first[0].total_records, first[0].total_pages) != (
        second[0].total_records,
        second[0].total_pages,
    ):
        raise ListingRejected("ENUMERATION")
    return ListingEnumeration(first[0].total_records, first[0].total_pages, rows, first, second)
