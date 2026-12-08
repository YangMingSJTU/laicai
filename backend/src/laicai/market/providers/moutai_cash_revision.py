"""Pure, fail-closed parser for the reviewed 600519 annual revision template.

The buyback-completion paragraph is not cash-distribution completion. These
terms require separate implementation, publication and economic-unit evidence
before any downstream cash event or yield calculation can be admitted.
"""

import re
import unicodedata
from datetime import date

from pydantic import ValidationError

from laicai.market.stock_cash_revision_contract import (
    MAX_TEXT_CHARACTERS,
    SOURCE_URL,
    StockCashRevision,
    StockCashRevisionRejected,
)

_INTEGER = r"(?:0|[1-9][0-9]{0,2}(?:,[0-9]{3}){1,4}|[1-9][0-9]{0,14})"
_CASH = r"(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,8})?"
_ADJUSTED_CASH = r"(?:0|[1-9][0-9]{0,3})\.[0-9]{5}"
_MONEY = _INTEGER + r"\.[0-9]{2}"
_DAY = r"[0-9]{4}年[0-9]{1,2}月[0-9]{1,2}日"

# Full reviewed prose, not a search for a dividend amount or "实施完成".
# Every repeated placeholder is an exact back-reference. Unknown clauses,
# missing sections and a single contradictory formula/summary all reject.
_TEMPLATE = """
证券简称:贵州茅台证券代码:600519编号:临2026-022
贵州茅台酒股份有限公司
关于调整2025年年度利润分配方案每股分红金额的公告
本公司董事会及全体董事保证本公告内容不存在任何虚假记载、误导性陈述或者重大遗漏,
并对其内容的真实性、准确性和完整性承担法律责任。
重要内容提示:
●每股拟派发现金红利金额:由{original_cash_per_share}元(含税)调整为{adjusted_cash_per_share}元(含税)。
●截至本公告日,公司总股本为{adjusted_total_shares}股,回购专用证券账户内股份数为{adjusted_excluded_shares}股,
总股本扣除回购专用证券账户内的股份数为{adjusted_eligible_shares}股。公司将按照维持分配总额不变的原则,
调整后每股派发现金红利{adjusted_cash_per_share}元(含税),共计派发现金红利{adjusted_rounded_total_cash}元(含税),
与董事会决议金额不一致系每股现金红利的尾数四舍五入所致。
一、由董事会制订的2025年年度利润分配方案
公司于{board_approved_on}召开第四届董事会2026年度第六次会议,
审议通过了《关于2025年年度利润分配方案及2026年中期利润分配安排的议案》,
公司拟以实施权益分派股权登记日登记的总股本扣除回购专用账户内的股份为基数,
实施2025年年度利润分配,向全体股东每股派发现金红利{original_cash_per_share}元(含税),
截至{prior_basis_on},公司总股本为{original_total_shares}股,
回购专用账户内的股份数为{original_excluded_shares}股,
总股本扣除回购专用账户内的股份数为{original_eligible_shares}股,
以此计算合计拟派发现金红利{original_intended_total_cash}元(含税)。
在实施权益分派的股权登记日前公司总股本扣除回购专用账户内的股份数如发生变动的,
将维持分配总额不变,相应调整每股分配比例,并将在相关公告中披露。
二、本次调整每股分配比例情况
{cancellation_on},公司披露了《关于股份回购实施结果暨股份变动的公告》,
公司回购股份实施完成,实际回购公司股份{cancelled_shares}股,
并于{cancellation_on}在中国证券登记结算有限责任公司上海分公司将全部回购股份注销。
截至本公告披露日,公司总股本为{adjusted_total_shares}股,公司按照维持分配总额不变的原则,
对2025年年度利润分配方案的每股分配比例进行调整,
调整后每股派发现金红利{adjusted_cash_per_share}元(含税)。具体情况如下:
调整后每股派发现金红利=原定利润分配总额÷(公司总股本-回购专用证券账户内股份数)
={original_intended_total_cash}÷({adjusted_total_shares}-{adjusted_excluded_shares})
={adjusted_cash_per_share}元(含税,四舍五入保留小数点后五位)
利润分配总额=调整后每股派发现金红利×(公司总股本-回购专用证券账户内股份数)
={adjusted_cash_per_share}×({adjusted_total_shares}-{adjusted_excluded_shares})
={adjusted_rounded_total_cash}元(含税,保留小数点后两位)
综上所述,公司2025年年度利润分配以方案实施前总股本扣除回购专用证券账户内的股份数
{adjusted_eligible_shares}股为基数,每股派发现金红利{adjusted_cash_per_share}元(含税),
共计派发现金红利{adjusted_rounded_total_cash}元(含税),
与董事会决议金额不一致系每股现金红利的尾数四舍五入所致。
在实施权益分派的股权登记日前公司总股本扣除回购专用账户内的股份数如发生变动的,
将维持分配总额不变,相应调整每股分配比例,并将在相关公告中披露。
特此公告。
贵州茅台酒股份有限公司董事会2026年6月3日
"""
_INTEGER_FIELDS = frozenset(
    {
        "original_total_shares",
        "original_excluded_shares",
        "original_eligible_shares",
        "cancelled_shares",
        "adjusted_total_shares",
        "adjusted_excluded_shares",
        "adjusted_eligible_shares",
    }
)
_DATE_FIELDS = frozenset({"prior_basis_on", "board_approved_on", "cancellation_on"})
_MONEY_FIELDS = frozenset({"original_intended_total_cash", "adjusted_rounded_total_cash"})


def _reviewed_pattern():
    template = re.sub(r"\s+", "", _TEMPLATE)
    pattern, seen, offset = [], set(), 0
    for placeholder in re.finditer(r"\{([a-z_]+)\}", template):
        key = placeholder[1]
        pattern.append(re.escape(template[offset : placeholder.start()]))
        if key in seen:
            pattern.append(f"(?P={key})")
        else:
            kind = (
                _INTEGER
                if key in _INTEGER_FIELDS
                else _DAY
                if key in _DATE_FIELDS
                else _MONEY
                if key in _MONEY_FIELDS
                else _ADJUSTED_CASH
                if key == "adjusted_cash_per_share"
                else _CASH
            )
            pattern.append(f"(?P<{key}>{kind})")
            seen.add(key)
        offset = placeholder.end()
    pattern.append(re.escape(template[offset:]))
    return re.compile("".join(pattern))


_PATTERN = _reviewed_pattern()


def _canonical_cash(value):
    value = value.replace(",", "")
    return value.rstrip("0").rstrip(".") if "." in value else value


def _source_day(value):
    match = re.fullmatch(r"([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日", value)
    try:
        return date(*(int(part) for part in match.groups()))
    except ValueError:
        raise StockCashRevisionRejected("STOCK_CASH_REVISION_TIME_INVALID") from None


def parse_revision(text, *, url, document_sha256, document_size, received_at) -> StockCashRevision:
    """Validate the full reviewed template and return only unverified terms."""
    if type(text) is not str or not 0 < len(text) <= MAX_TEXT_CHARACTERS:
        raise StockCashRevisionRejected("STOCK_CASH_REVISION_INPUT_INVALID")
    if any(ord(character) < 32 and character not in "\n\r\t\f" for character in text):
        raise StockCashRevisionRejected("STOCK_CASH_REVISION_INPUT_INVALID")
    if type(url) is not str or url != SOURCE_URL:
        raise StockCashRevisionRejected("STOCK_CASH_REVISION_SOURCE_INVALID")
    normalized = unicodedata.normalize("NFKC", text)
    if re.findall(r"(?m)^[ \t]*([0-9]+)[ \t]*$", normalized) != ["1", "2", "3"]:
        raise StockCashRevisionRejected("STOCK_CASH_REVISION_TEMPLATE_UNSUPPORTED")
    normalized = re.sub(r"(?m)^[ \t]*[0-9]+[ \t]*$", "", normalized)
    compact = re.sub(r"\s+", "", normalized)
    if len(compact) > MAX_TEXT_CHARACTERS or (match := _PATTERN.fullmatch(compact)) is None:
        raise StockCashRevisionRejected("STOCK_CASH_REVISION_TEMPLATE_UNSUPPORTED")
    values = {}
    for key, value in match.groupdict().items():
        values[key] = (
            int(value.replace(",", ""))
            if key in _INTEGER_FIELDS
            else _source_day(value)
            if key in _DATE_FIELDS
            else _canonical_cash(value)
        )
    try:
        return StockCashRevision(
            **values,
            published_on=date(2026, 6, 3),
            document_url=url,
            document_sha256=document_sha256,
            document_size=document_size,
            received_at=received_at,
        )
    except (ValidationError, ValueError, TypeError):
        raise StockCashRevisionRejected("STOCK_CASH_REVISION_TERMS_INVALID") from None
