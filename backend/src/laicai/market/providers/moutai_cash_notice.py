"""Pure parser for two reviewed 600519 implementation-notice text templates.

No extraction, HTTP, database, admission or actual-implementation inference.
A future collector must decode the original PDF bytes and bind their receipt.
"""

import re
import unicodedata
from datetime import date
from decimal import Decimal
from fractions import Fraction

from pydantic import ValidationError

from laicai.market.stock_cash_notice_contract import (
    ISSUER,
    MAX_TEXT_CHARACTERS,
    StockCashNotice,
    StockCashNoticeRejected,
    reviewed_notice,
)

_ASSURANCE = (
    "本公司董事会及全体董事保证本公告内容不存在任何虚假记载、误导性陈述或者"
    "重大遗漏,并对其内容的真实性、准确性和完整性承担法律责任。"
)
_OBJECTS = (
    "截至股权登记日下午上海证券交易所收市后,在中国证券登记结算有限责任公司上海分公司"
    r"\(以下简称“中国结算上海分公司”\)登记在册的(?:本)?公司全体股东。"
)
_SELF_PAID = (
    "股东中国贵州茅台酒厂\\(集团\\)有限责任公司、贵州茅台酒厂\\(集团\\)技术开发有限公司、"
    "贵州金融控股集团有限责任公司\\(贵州贵民投资集团有限责任公司\\)、贵州省国有资本运营"
    "有限责任公司的现金红利由(?:本)?公司自行发放。"
)
_CASH = r"(?:0|[1-9][0-9]{0,3})(?:\.[0-9]{1,8})?"
_INTEGER = r"(?:[1-9][0-9]{0,2}(?:,[0-9]{3})+|[1-9][0-9]{0,14})"
_SLASH_DAY = r"[0-9]{4}/[0-9]{1,2}/[0-9]{1,2}"
_TABLE_HEADER = "股份类别股权登记日最后交易日除权(息)日现金红利发放日"
_METHOD = (
    "除公司自行发放现金红利的股东外,其他股东的现金红利委托中国结算上海分公司通过其资金清算系统"
    "{comma}向股权登记日上海证券交易所收市后登记在册并在上海证券交易所各会员办理了指定交易的"
    "股东派发。已办理指定交易的股东可于红利发放日在其指定的证券营业部领取现金红利,未办理指定"
    "交易的股东红利暂由中国结算上海分公司保管,待办理指定交易后再进行派发。"
)
# These are the reviewed legal paragraphs, not a general prose/keyword parser.
# Cash remains a captured value; unknown added clauses reject the whole notice.
_TAX_TEMPLATES = (
    "对于持有公司股份的个人股东和证券投资基金,根据《关于上市公司股息红利差别化个人所得税政策"
    "有关问题的通知》(财税〔2015〕101号)和《关于实施上市公司股息红利差别化个人所得税政策有关"
    "问题的通知》(财税〔2012〕85号)的规定,从公开发行和转让市场取得的公司股票,持股期限超过1年"
    "的,股息红利所得暂免征收个人所得税,每股派发现金红利人民币__CASH__元;持股1年以内(含1年)的,"
    "公司暂不扣缴个人所得税,每股派发现金红利人民币__CASH__元,待转让股票时,中国结算上海分公司"
    "根据其持股期限计算应纳税额,由证券公司等股份托管机构从个人资金账户中扣收并划付中国结算上海"
    "分公司,中国结算上海分公司于次月5个工作日内划付{company},{company}在收到税款当月的法定申报"
    "期内向主管税务机关申报缴纳。具体实际税负为:持股期限在1个月以内(含1个月)的,其股息红利所得"
    "全额计入应纳税所得额,实际税负为20%;持股期限在1个月以上至1年(含1年)的,暂减按50%计入应纳税"
    "所得额,实际税负为10%。",
    "对于合格境外机构投资者(QFII)股东,根据《关于中国居民企业向QFII支付股息、红利、利息代扣代缴"
    "企业所得税有关问题的通知》(国税函〔2009〕47号)的规定,按10%的税率代扣代缴企业所得税后,"
    "每股派发现金红利人民币__CASH__元;如该类股东认为其取得的股息红利收入需要享受税收协定(安排)"
    "待遇的,可按照相关规定在取得股息红利后自行向主管税务机关提出申请。",
    "对于通过沪港通投资公司股份的香港市场投资者(包括企业和个人),其股息红利将由公司通过中国结算"
    "上海分公司按股票名义持有人账户以人民币派发,根据《关于沪港股票市场交易互联互通机制试点有关"
    "税收政策的通知》(财税〔2014〕81号)的规定,按照10%的税率代扣代缴所得税后,每股派发现金红利"
    "人民币__CASH__元。",
    "对于其他机构投资者和法人股东,公司将不代扣代缴企业所得税,每股派发现金红利人民币__CASH__元。",
)
_UNSUPPORTED = (
    "更正",
    "修订",
    "补充公告",
    "取消",
    "撤销",
    "调整",
    "转增",
    "送股",
    "股票红利",
    "非现金",
    "实物",
    "配股",
    "美元",
    "港元",
    "B股",
    "H股",
)


def _split(text, marker):
    if text.count(marker) != 1:
        raise ValueError
    return text.split(marker)


def _match(pattern, text):
    match = re.fullmatch(pattern, text)
    if match is None:
        raise ValueError
    return match


def _source_cash(value):
    _match(_CASH, value)
    if not Decimal(0) < Decimal(value) <= Decimal(1000):
        raise ValueError
    return value.rstrip("0").rstrip(".") if "." in value else value


def _table(text):
    match = _match(
        re.escape(_TABLE_HEADER) + rf"A股({_SLASH_DAY})-({_SLASH_DAY})({_SLASH_DAY})", text
    )
    return tuple(date(*(int(part) for part in value.split("/"))) for value in match.groups())


def _round_fraction(value, digits):
    scaled = value * 10**digits
    rounded = (scaled.numerator * 2 + scaled.denominator) // (scaled.denominator * 2)
    return Fraction(rounded, 10**digits)


def _tax(text, gross, period):
    # Tax-specific numbers are never candidates for the main gross amount.
    numbers = list(re.finditer(r"(?<![0-9])([0-9]+)\.(?=[\u4e00-\u9fff])", text))
    if [match[1] for match in numbers] != ["1", "2", "3", "4"] or numbers[0].start() != 0:
        raise ValueError
    paragraphs = [
        text[match.end() : numbers[index + 1].start() if index < 3 else len(text)]
        for index, match in enumerate(numbers)
    ]
    net_values = []
    for index, (paragraph, template) in enumerate(zip(paragraphs, _TAX_TEMPLATES, strict=True)):
        literal = template.format(company="本公司" if period == "annual" else "公司")
        pattern = re.escape(literal).replace("__CASH__", f"({_CASH})")
        values = _match(pattern, paragraph).groups()
        if index in (0, 3):
            if any(_source_cash(value) != gross for value in values):
                raise ValueError
        else:
            net = values[0]
            precision = len(net.split(".")[1]) if "." in net else 0
            if precision != (5 if period == "annual" else 4):
                raise ValueError
            if Fraction(Decimal(_source_cash(net))) != _round_fraction(
                Fraction(Decimal(gross)) * Fraction(9, 10), precision
            ):
                raise ValueError
            net_values.append(Decimal(net))
    if len(set(net_values)) != 1:
        raise ValueError


def parse_notice(text, *, url, document_sha256, document_size, received_at) -> StockCashNotice:
    """Return only strictly cross-checked, still-unverified public notice terms."""
    try:
        notice = reviewed_notice(url)
        if type(text) is not str or not 0 < len(text) <= MAX_TEXT_CHARACTERS:
            raise StockCashNoticeRejected("STOCK_CASH_NOTICE_INPUT_INVALID")
        if any(ord(character) < 32 and character not in "\n\r\t\f" for character in text):
            raise StockCashNoticeRejected("STOCK_CASH_NOTICE_INPUT_INVALID")
        normalized = unicodedata.normalize("NFKC", text)
        pages = re.findall(r"(?m)^[ \t]*([0-9]+)[ \t]*$", normalized)
        if pages != ["1", "2", "3", "4"]:
            raise ValueError
        normalized = re.sub(r"(?m)^[ \t]*[0-9]+[ \t]*$", "", normalized)
        compact = re.sub(r"\s+", "", normalized).replace("\uf06c", "")
        if len(compact) > MAX_TEXT_CHARACTERS or any(word in compact for word in _UNSUPPORTED):
            raise ValueError
        if "送转" in compact.replace("差异化分红送转:否", ""):
            raise ValueError
        if any(
            compact.count(label) != count
            for label, count in (
                ("证券代码", 1),
                ("证券简称", 1),
                ("公告编号", 1),
                (ISSUER, 3),
                ("权益分派实施公告", 1),
                ("股份类别", 2),
                ("每股", 8),
                ("每股现金红利", 1),
                ("每股派发现金红利", 6),
            )
        ):
            raise ValueError
        period = f"{notice.fiscal_year}年" + (
            "中期" if notice.fiscal_period == "interim" else "年度"
        )
        heading = "股东大会" if notice.fiscal_period == "interim" else "股东会"
        header, remaining = _split(compact, "重要内容提示:")
        _match(
            "证券代码:600519证券简称:贵州茅台公告编号:"
            + re.escape(notice.notice_id + ISSUER + period)
            + "权益分派实施公告"
            + re.escape(_ASSURANCE),
            header,
        )
        hint, remaining = _split(remaining, f"一、通过分配方案的{heading}届次和日期")
        adoption, remaining = _split(remaining, "二、分配方案")
        allocation, remaining = _split(remaining, "三、相关日期")
        table, remaining = _split(remaining, "四、分配实施办法")
        implementation, remaining = _split(remaining, "五、有关咨询办法")
        contact, footer = _split(remaining, "特此公告。")
        _match("联系部门:公司董事会办公室联系电话:0851-22386002", contact)
        published = _match(
            re.escape(ISSUER) + r"董事会([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日", footer
        )
        if date(*(int(value) for value in published.groups())) != notice.published_on:
            raise ValueError
        summary = _match(
            rf"每股分配比例A股每股现金红利({_CASH})元(?:\(含税\))?相关日期(.+)差异化分红送转:否",
            hint,
        )
        if summary[2] != table:
            raise ValueError
        record_day, ex_day, pay_day = _table(table)
        meeting_prefix = re.escape(f"本次利润分配方案经{ISSUER}")
        if notice.fiscal_period == "annual":
            meeting = _match(
                meeting_prefix
                + r"\(以下简称“公司”或“本公司”\)([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日的"
                + str(notice.fiscal_year)
                + r"年度股东会审议通过。",
                adoption,
            )
        else:
            meeting = _match(
                meeting_prefix
                + r"\(以下简称“公司”\)([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日召开的"
                + str(notice.fiscal_year)
                + r"年第一次临时股东大会审议通过。",
                adoption,
            )
        approved_day = date(*(int(value) for value in meeting.groups()))
        if approved_day.year != notice.published_on.year or approved_day > notice.published_on:
            raise ValueError
        scheme = _match(
            re.escape("(一)发放年度:" + period + "(二)分派对象:")
            + _OBJECTS
            + re.escape("(三)分配方案:本次利润分配以方案实施前的公司总股本")
            + ("扣除回购专用账户内的股份" if notice.fiscal_period == "annual" else "")
            + rf"({_INTEGER})股为基数,每股派发现金红利({_CASH})元\(含税\),共计派发现金红利"
            + rf"({_INTEGER}(?:\.[0-9]{{1,2}})?)元(?:\(含税\))?。",
            allocation,
        )
        shares = int(scheme[1].replace(",", ""))
        gross = _source_cash(scheme[2])
        total = Decimal(scheme[3].replace(",", ""))
        if (
            not 1 <= shares <= 10**12
            or not 0 < total <= 10**15
            or gross != _source_cash(summary[1])
            or Fraction(total) != _round_fraction(Fraction(Decimal(gross)) * shares, 2)
        ):
            raise ValueError
        empty, implementation = _split(implementation, "(一)实施办法")
        method, implementation = _split(implementation, "(二)自行发放对象")
        self_paid, taxes = _split(implementation, "(三)扣税说明")
        if empty or method != _METHOD.format(comma="," if notice.fiscal_period == "annual" else ""):
            raise ValueError
        _match(_SELF_PAID, self_paid)
        _tax(taxes, gross, notice.fiscal_period)
        return StockCashNotice(
            notice_id=notice.notice_id,
            published_on=notice.published_on,
            fiscal_year=notice.fiscal_year,
            fiscal_period=notice.fiscal_period,
            scheduled_record_date=record_day,
            scheduled_ex_date=ex_day,
            scheduled_payment_date=pay_day,
            gross_cash_per_ex_date_share=gross,
            differential_distribution=False,
            document_url=url,
            document_sha256=document_sha256,
            document_size=document_size,
            received_at=received_at,
        )
    except StockCashNoticeRejected:
        raise
    except (ValueError, TypeError, ArithmeticError, ValidationError, UnicodeError):
        raise StockCashNoticeRejected("STOCK_CASH_NOTICE_TEMPLATE_UNSUPPORTED") from None
