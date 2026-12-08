"""Small synthetic notice texts; no ignored source files, network or PDF decoding."""

from datetime import date
from decimal import Decimal, Inexact, localcontext
from fractions import Fraction

import pytest
from pydantic import ValidationError

from laicai.market.providers.moutai_cash_notice import parse_notice
from laicai.market.stock_cash_notice_contract import (
    ANNUAL_SOURCE_URLS,
    INTERIM_SOURCE_URL,
    MAX_DOCUMENT_BYTES,
    MAX_TEXT_CHARACTERS,
    StockCashNotice,
    StockCashNoticeRejected,
)

ISSUER = "贵州茅台酒股份有限公司"
RECEIVED = "2026-10-23T03:32:32.0276731Z"
ASSURANCE = (
    "本公司董事会及全体董事保证本公告内容不存在任何虚假记载、误导性陈述或者"
    "重大遗漏，并对其内容的真实性、准确性和完整性承担法律责任。"
)
OBJECTS = (
    "截至股权登记日下午上海证券交易所收市后，在中国证券登记结算有限责任公司上海分公司"
    "（以下简称“中国结算上海分公司”）登记在册的公司全体股东。"
)
SELF_PAID = (
    "股东中国贵州茅台酒厂（集团）有限责任公司、贵州茅台酒厂（集团）技术开发有限公司、"
    "贵州金融控股集团有限责任公司（贵州贵民投资集团有限责任公司）、贵州省国有资本运营"
    "有限责任公司的现金红利由公司自行发放。"
)
TABLE_HEADER = "股份类别 股权登记日 最后交易日 除权（息）日 现金红利发放日"


def _rounded(value: Fraction, digits: int) -> str:
    scaled = value * 10**digits
    integer = (scaled.numerator * 2 + scaled.denominator) // (2 * scaled.denominator)
    whole, fraction = divmod(integer, 10**digits)
    return f"{whole}.{fraction:0{digits}d}"


def template(period="interim", *, cash=None):
    """All sections and four printed page markers, not a copy of either PDF."""
    annual = period == "annual"
    gross = cash or ("28.02423" if annual else "23.957")
    shares = 1_250_081_601 if annual else 1_252_270_215
    net = _rounded(Fraction(Decimal(gross)) * Fraction(9, 10), 5 if annual else 4)
    total = _rounded(Fraction(Decimal(gross)) * shares, 2)
    label = "2025年年度" if annual else "2025年中期"
    identifier = "2026-027" if annual else "2025-053"
    publication = "2026年6月22日" if annual else "2025年12月11日"
    dates = "2026/6/25 － 2026/6/26 2026/6/26" if annual else "2025/12/18 － 2025/12/19 2025/12/19"
    heading = "股东会" if annual else "股东大会"
    meeting = (
        "（以下简称“公司”或“本公司”）2026年6月11日的2025年度股东会"
        if annual
        else "（以下简称“公司”）2025年11月28日召开的2025年第一次临时股东大会"
    )
    base = "扣除回购专用账户内的股份" if annual else ""
    hint_tax = "" if annual else "（含税）"
    company = "本公司" if annual else "公司"
    comma = "，" if annual else ""
    return f"""1
证券代码：600519 证券简称：贵州茅台 公告编号：临 {identifier}
{ISSUER}{label}权益分派实施公告
{ASSURANCE}
重要内容提示：
 每股分配比例
A股每股现金红利{gross}元{hint_tax}
 相关日期
{TABLE_HEADER}
Ａ股 {dates}
 差异化分红送转：否
一、通过分配方案的{heading}届次和日期
本次利润分配方案经{ISSUER}{meeting}审议通过。
二、分配方案
（一）发放年度：{label}
（二）分派对象：
{OBJECTS}
2
（三）分配方案：
本次利润分配以方案实施前的公司总股本{base}{shares:,}股为基数，
每股派发现金红利{gross}元（含税），共计派发现金红利{total}元。
三、相关日期
{TABLE_HEADER}
Ａ股 {dates}
四、分配实施办法
（一）实施办法
除公司自行发放现金红利的股东外，其他股东的现金红利委托中国结算上海分公司通过其资金清算系统{comma}
向股权登记日上海证券交易所收市后登记在册并在上海证券交易所各会员办理了指定交易的股东派发。
已办理指定交易的股东可于红利发放日在其指定的证券营业部领取现金红利，未办理指定交易的股东红利
暂由中国结算上海分公司保管，待办理指定交易后再进行派发。
（二）自行发放对象
{SELF_PAID}
3
（三）扣税说明
1.对于持有公司股份的个人股东和证券投资基金，根据《关于上市公司股息红利差别化个人所得税政策
有关问题的通知》（财税〔2015〕101号）和《关于实施上市公司股息红利差别化个人所得税政策有关
问题的通知》（财税〔2012〕85号）的规定，从公开发行和转让市场取得的公司股票，持股期限超过1年
的，股息红利所得暂免征收个人所得税，每股派发现金红利人民币{gross}元；持股1年以内（含1年）的，
公司暂不扣缴个人所得税，每股派发现金红利人民币{gross}元，待转让股票时，中国结算上海分公司
根据其持股期限计算应纳税额，由证券公司等股份托管机构从个人资金账户中扣收并划付中国结算上海
分公司，中国结算上海分公司于次月5个工作日内划付{company}，{company}在收到税款当月的法定申报
期内向主管税务机关申报缴纳。具体实际税负为：持股期限在1个月以内（含1个月）的，其股息红利所得
全额计入应纳税所得额，实际税负为20%；持股期限在1个月以上至1年（含1年）的，暂减按50%计入应纳税
所得额，实际税负为10%。
2.对于合格境外机构投资者（QFII）股东，根据《关于中国居民企业向QFII支付股息、红利、利息代扣代缴
企业所得税有关问题的通知》（国税函〔2009〕47号）的规定，按10%的税率代扣代缴企业所得税后，
每股派发现金红利人民币{net}元；如该类股东认为其取得的股息红利收入需要享受税收协定（安排）
待遇的，可按照相关规定在取得股息红利后自行向主管税务机关提出申请。
4
3.对于通过沪港通投资公司股份的香港市场投资者（包括企业和个人），其股息红利将由公司通过中国结算
上海分公司按股票名义持有人账户以人民币派发，根据《关于沪港股票市场交易互联互通机制试点有关
税收政策的通知》（财税〔2014〕81号）的规定，按照10%的税率代扣代缴所得税后，每股派发现金红利
人民币{net}元。
4.对于其他机构投资者和法人股东，公司将不代扣代缴企业所得税，
每股派发现金红利人民币{gross}元。
五、有关咨询办法
联系部门：公司董事会办公室
联系电话：0851－22386002
特此公告。
{ISSUER}董事会
{publication}"""


def metadata(period="interim", **updates):
    return {
        "url": ANNUAL_SOURCE_URLS[0] if period == "annual" else INTERIM_SOURCE_URL,
        "document_sha256": "a" * 64,
        "document_size": 100_000,
        "received_at": RECEIVED,
        **updates,
    }


def parsed(period="interim", **updates):
    return parse_notice(template(period), **metadata(period, **updates))


@pytest.mark.parametrize(
    ("period", "notice_id", "published", "cash", "record", "ex"),
    [
        ("interim", "临2025-053", "2025-12-11", "23.957", "2025-12-18", "2025-12-19"),
        ("annual", "临2026-027", "2026-06-22", "28.02423", "2026-06-25", "2026-06-26"),
    ],
)
def test_known_templates_return_only_unverified_notice_terms(
    period, notice_id, published, cash, record, ex
):
    result = parsed(period)
    assert isinstance(result, StockCashNotice)
    assert result.notice_id == notice_id
    assert result.published_on == date.fromisoformat(published)
    assert result.fiscal_year == 2025
    assert result.fiscal_period == period
    assert result.scheduled_record_date == date.fromisoformat(record)
    assert result.scheduled_ex_date == result.scheduled_payment_date == date.fromisoformat(ex)
    assert result.gross_cash_per_ex_date_share == cash
    assert result.currency == "CNY"
    assert result.cash_unit == "yuan_per_ex_date_share"
    assert result.terms_status == "implementation_notice"
    assert result.differential_distribution is False
    assert result.implementation_status == result.payment_status == "unverified"
    assert result.economic_coverage == "unverified"
    assert result.received_at == RECEIVED
    assert result.document_sha256 == "a" * 64
    assert result.document_size == 100_000
    assert result.document_url == metadata(period)["url"]
    assert "implemented_at" not in type(result).model_fields
    assert "unit_coverage" not in type(result).model_fields


def test_amount_comes_from_agreeing_text_not_a_notice_id_cash_constant():
    result = parse_notice(template(cash="1.25"), **metadata())
    assert result.gross_cash_per_ex_date_share == "1.25"


@pytest.mark.parametrize("url", ANNUAL_SOURCE_URLS)
def test_observed_annual_aliases_preserve_actual_supplied_document_identity(url):
    result = parsed("annual", url=url, document_sha256="b" * 64)
    assert result.document_url == url
    assert result.document_sha256 == "b" * 64
    assert result.notice_id == "临2026-027"


def test_reupload_path_does_not_become_publication_date_or_midnight():
    result = parsed()
    assert "/2025-12/24/" in result.document_url
    assert result.published_on == date(2025, 12, 11)
    assert type(result.published_on) is date


@pytest.mark.parametrize("period", ["interim", "annual"])
def test_pdf_layout_spaces_fullwidth_characters_and_page_breaks_are_supported(period):
    text = template(period).replace("每股派发现金红利", "每 股 派 发 现 金 红 利")
    text = text.replace("除权（息）日", "除权（息）\n日").replace("公告编号：临 ", "公告编号：临\t")
    assert parse_notice(text, **metadata(period)).gross_cash_per_ex_date_share == (
        "23.957" if period == "interim" else "28.02423"
    )


@pytest.mark.parametrize("period", ["interim", "annual"])
@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("证券代码：600519", "证券代码：600518"),
        ("证券简称：贵州茅台", "证券简称：其他公司"),
        (ISSUER, "其他酒股份有限公司"),
        ("公告编号：临 ", "公告编号：临 更正"),
        ("权益分派实施公告", "权益分派实施公告（更正）"),
        ("（一）发放年度：2025年", "（一）发放年度：2024年"),
        ("A股每股现金红利", "A股每10股现金红利"),
        ("A股每股现金红利", "A股每份现金红利"),
        ("元（含税），共计", "元（税后），共计"),
        ("差异化分红送转：否", "差异化分红送转：是"),
        ("差异化分红送转：否", "差异化分红送转：未知"),
        ("（三）分配方案：", "（三）分配方案：每股转增1股。"),
        ("（三）分配方案：", "（三）分配方案：送股方案另行实施。"),
        ("（三）分配方案：", "（三）分配方案：非现金方案。"),
        ("（三）分配方案：", "（三）分配方案：本次方案调整。"),
        ("差异化分红送转：否", "差异化分红送转：否\nA股 2026/6/25 － 2026/6/26 2026/6/26"),
        ("3\n（三）扣税说明", "3\n（三）扣税说明\n5.未知股东每股派发现金红利人民币1元。"),
        ("特此公告。", "特此公告。\n附加未知条款"),
    ],
)
def test_identity_period_unit_unsupported_and_extra_rows_reject(period, before, after):
    text = template(period)
    assert before in text
    with pytest.raises(StockCashNoticeRejected):
        parse_notice(text.replace(before, after), **metadata(period))


@pytest.mark.parametrize("period", ["interim", "annual"])
@pytest.mark.parametrize("section", ["hint", "body", "tax", "first_table", "second_table"])
def test_duplicate_terms_must_agree_not_first_match_wins(period, section):
    text = template(period)
    cash = "28.02423" if period == "annual" else "23.957"
    if section == "hint":
        text = text.replace(f"A股每股现金红利{cash}", "A股每股现金红利1", 1)
    elif section == "body":
        text = text.replace(f"每股派发现金红利{cash}元（含税）", "每股派发现金红利2元（含税）", 1)
    elif section == "tax":
        text = text.replace(f"每股派发现金红利人民币{cash}元", "每股派发现金红利人民币3元", 1)
    else:
        original = "2026/6/25" if period == "annual" else "2025/12/18"
        replacement = "2026/6/24" if period == "annual" else "2025/12/17"
        if section == "first_table":
            text = text.replace(original, replacement, 1)
        else:
            split = text.index("三、相关日期")
            text = text[:split] + text[split:].replace(original, replacement, 1)
    with pytest.raises(StockCashNoticeRejected):
        parse_notice(text, **metadata(period))


@pytest.mark.parametrize("period", ["interim", "annual"])
def test_net_cash_cannot_replace_gross_even_if_paired_with_the_same_notice(period):
    text = template(period)
    cash = "28.02423" if period == "annual" else "23.957"
    net = "25.22181" if period == "annual" else "21.5613"
    with pytest.raises(StockCashNoticeRejected):
        parse_notice(text.replace(cash, net, 2), **metadata(period))


@pytest.mark.parametrize("period", ["interim", "annual"])
@pytest.mark.parametrize("section", ["method", "personal_tax", "qfii_tax", "hk_tax", "other_tax"])
def test_unknown_implementation_or_tax_clause_rejects_instead_of_being_ignored(period, section):
    text = template(period)
    if section == "method":
        text = text.replace("（二）自行发放对象", "另附未知经济条款。\n（二）自行发放对象")
    else:
        marker = {
            "personal_tax": "1.对于持有公司股份的个人股东和证券投资基金，",
            "qfii_tax": "2.对于合格境外机构投资者（QFII）股东，",
            "hk_tax": "3.对于通过沪港通投资公司股份的香港市场投资者（包括企业和个人），",
            "other_tax": "4.对于其他机构投资者和法人股东，",
        }[section]
        assert marker in text
        text = text.replace(marker, marker + "另附未知经济条款，")
    with pytest.raises(StockCashNoticeRejected):
        parse_notice(text, **metadata(period))


@pytest.mark.parametrize(
    "updates",
    [
        {"url": "https://moutaichina.com/not-observed.pdf"},
        {"url": INTERIM_SOURCE_URL.replace("https:", "http:")},
        {"url": INTERIM_SOURCE_URL + "?download=1"},
        {"url": INTERIM_SOURCE_URL + "#notice"},
        {"url": INTERIM_SOURCE_URL.replace("www.moutaichina.com", "www.moutaichina.com.evil")},
        {"url": ANNUAL_SOURCE_URLS[0]},
        {"url": None},
        {"document_sha256": "A" * 64},
        {"document_sha256": "a" * 63},
        {"document_sha256": 12},
        {"document_size": 0},
        {"document_size": MAX_DOCUMENT_BYTES + 1},
        {"document_size": True},
        {"document_size": 100_000.0},
        {"received_at": "2025-12-10T15:59:59Z"},
        {"received_at": "2026-10-23T03:32:32"},
        {"received_at": "2026-10-23T11:32:32+08:00"},
        {"received_at": "2026-13-23T03:32:32Z"},
        {"received_at": "2026-10-23T03:32:32.12345678Z"},
        {"received_at": None},
    ],
)
def test_source_metadata_types_bounds_and_time_fail_closed(updates):
    with pytest.raises(StockCashNoticeRejected) as rejected:
        parse_notice(template(), **metadata(**updates))
    assert str(rejected.value) == rejected.value.code
    assert str(rejected.value).startswith("STOCK_CASH_NOTICE_")
    assert "evil" not in str(rejected.value)


@pytest.mark.parametrize(
    "text",
    [None, b"600519", "", "x" * (MAX_TEXT_CHARACTERS + 1)],
    ids=["none", "bytes", "empty", "oversize"],
)
def test_text_type_and_size_reject_without_diagnostics(text):
    with pytest.raises(StockCashNoticeRejected):
        parse_notice(text, **metadata())


@pytest.mark.parametrize("period", ["interim", "annual"])
@pytest.mark.parametrize(
    "edit",
    [
        "duplicate_header",
        "duplicate_notice",
        "missing_page",
        "extra_page",
        "null",
        "publication",
        "number",
    ],
)
def test_ambiguous_duplicate_and_unreviewed_date_reject(period, edit):
    text = template(period)
    if edit == "duplicate_header":
        text = text.replace("重要内容提示：", "证券代码：600519\n重要内容提示：")
    elif edit == "duplicate_notice":
        text += "\n" + text
    elif edit == "missing_page":
        text = text.replace("\n3\n", "\n")
    elif edit == "extra_page":
        text += "\n5\n"
    elif edit == "null":
        text += "\x00private"
    elif edit == "publication":
        text = text.replace(
            "2026年6月22日" if period == "annual" else "2025年12月11日",
            "2026年6月23日" if period == "annual" else "2025年12月24日",
        )
    else:
        text = text.replace(
            "2026-027" if period == "annual" else "2025-053",
            "2027-027" if period == "annual" else "2026-053",
        )
    with pytest.raises(StockCashNoticeRejected):
        parse_notice(text, **metadata(period))


def test_frozen_extra_forbidden_and_direct_model_semantic_mutations():
    result = parsed()
    with pytest.raises(ValidationError):
        result.notice_id = "临2026-027"
    payload = result.model_dump(mode="json")
    for updates in [
        {"extra": "not-admitted"},
        {"implementation_status": "implemented"},
        {"payment_status": "paid"},
        {"economic_coverage": "complete"},
        {"differential_distribution": 0},
        {"differential_distribution": True},
        {"gross_cash_per_ex_date_share": 23.957},
        {"gross_cash_per_ex_date_share": "0"},
        {"gross_cash_per_ex_date_share": "1000.00000001"},
        {"gross_cash_per_ex_date_share": "23.9570"},
        {"scheduled_ex_date": "2025-12-17"},
        {"scheduled_payment_date": "2025-12-18"},
        {"fiscal_year": True},
        {"currency": "USD"},
        {"published_on": "2025-12-24"},
    ]:
        with pytest.raises(ValidationError):
            StockCashNotice.model_validate({**payload, **updates})


def test_decimal_context_does_not_change_parsed_source_terms():
    with localcontext() as context:
        context.prec = 2
        context.traps[Inexact] = True
        result = parsed("annual")
    assert result.gross_cash_per_ex_date_share == "28.02423"


def test_received_utc_precision_and_beijing_date_are_preserved_not_rewritten():
    for received in ["2025-12-10T16:00:00Z", "2026-10-23T03:32:32.123456Z", RECEIVED]:
        assert parsed(received_at=received).received_at == received
    assert parsed(document_size=MAX_DOCUMENT_BYTES).document_size == MAX_DOCUMENT_BYTES
