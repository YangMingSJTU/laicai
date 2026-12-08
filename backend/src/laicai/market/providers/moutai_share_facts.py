"""Strict selected-page issuer share parsers, independent of cash and storage."""

import re
from datetime import date

from laicai.market.stock_share_fact_contract import (
    BOARD_URL,
    MAX_PAGE_CHARACTERS,
    REPORT_URL,
    MatchedStockShareFacts,
    ReportedStockShares,
    StockShareCancellationConfirmation,
    StockShareFactsRejected,
)

# These are complete reviewed selected pages, not searches for isolated numbers.
# Repeated share values are backreferences; unknown or missing prose rejects.
_BOARD_TEMPLATES = {
    1: (
        "1证券简称:贵州茅台证券代码:600519编号:临2026-025贵州茅"
        "台酒股份有限公司第五届董事会2026年度第一次会议决议公告本公司董事会及"
        "全体董事保证本公告内容不存在任何虚假记载、误导性陈述或者重大遗漏,并对其"
        "内容的真实性、准确性和完整性承担法律责任。一、董事会会议召开情况贵州茅台"
        "酒股份有限公司(以下简称“公司”)2025年度股东会决议形成后,公司第五"
        "届董事会2026年度第一次会议(以下简称“会议”)在征得全体董事一致同意"
        "豁免会议通知期限的情况下,于{meeting_on}下午在茅台会议中心召"
        "开。会议应出席董事7人,实际亲自出席董事7人。经公司半数以上董事共同推举"
        ",会议由陈华主持。会议的召开符合《中华人民共和国公司法》等法律、行政法规"
        "和《公司章程》的规定。二、董事会会议审议情况(一)《关于选举董事长的议案"
        "》同意:7票；反对:0票；弃权:0票。议案获得通过。会议选举陈华为公司第"
        "五届董事会董事长。(二)《关于确定董事会专门委员会设置及组成人选的议案》"
        "同意:7票；反对:0票；弃权:0票。议案获得通过。会议决定,由以下董事组"
        "成公司第五届董事会战略、审计、风险与合规管理、提名、薪酬与考核委员会。"
    ),
    2: (
        "21.董事会战略委员会主任委员:陈华委员:王莉、郭田勇、盛雷鸣、王鑫、周"
        "雪、韦芳2.董事会审计委员会主任委员:王鑫委员:郭田勇、盛雷鸣3.董事会"
        "风险与合规管理委员会主任委员:王莉委员:盛雷鸣、王鑫4.董事会提名委员会"
        "主任委员:盛雷鸣委员:陈华、郭田勇5.董事会薪酬与考核委员会主任委员:郭"
        "田勇委员:王鑫、周雪(三)《关于聘任高级管理人员的议案》同意:7票；反对"
        ":0票；弃权:0票。议案获得通过。会议决定,由王莉代行公司总经理职责,聘"
        "任涂华彬、向平、钟正强、张旭为公司副总经理,聘任余思明为公司财务总监、董"
        "事会秘书。公司董事会提名委员会对公司高级管理人员的任职资格进行了审查,同"
        "意将本议案提交董事会审议。公司董事会审计委员会也同意将聘任余思明为公司财"
        "务总监事宜提交董事会审议。(四)《关于聘任证券事务代表的议案》同意:7票"
        "；反对:0票；弃权:0票。议案获得通过。"
    ),
    3: (
        "3会议决定,聘任蔡聪应为公司证券事务代表。(五)《关于聘任内部审计机构负"
        "责人的议案》同意:7票；反对:0票；弃权:0票。议案获得通过。会议决定,"
        "聘任王凤为公司审计部部长。公司董事会审计委员会同意将本议案提交董事会审议"
        "。(六)《关于公司回购注销股份办理工商登记相关事宜的议案》同意:7票；反"
        "对:0票；弃权:0票。议案获得通过。公司已于{cancelled_on}"
        "在中国证券登记结算有限责任公司上海分公司注销了回购的股份{cancell"
        "ed_shares}股,公司总股本由{prior_total_share"
        "s}股调整为{result_total_shares}股。会议决定,根据"
        "股东会对董事会的授权,将《公司章程》相应条款中的公司注册资本修改为人民币"
        "{result_total_shares}元,公司已发行的股份总数修改为"
        "{result_total_shares}股,其他可能涉及变动的资料及文"
        "件条款同步进行修改,并办理工商变更登记手续。特此公告。附件:人员简历贵州"
        "茅台酒股份有限公司董事会{published_on}"
    ),
    4: (
        "4附件人员简历涂华彬,男,1975年6月生,中共党员,工程硕士。曾任贵州"
        "茅台酒股份有限公司总经理助理、生产管理部主任、新车间筹备组组长、生产党支"
        "部书记,贵州茅台酒厂(集团)习酒有限责任公司党委副书记、副董事长、总经理"
        ",贵州茅台酒股份有限公司党委委员、副总经理,贵州茅台酒股份有限公司和义兴"
        "酒业分公司党委书记、总经理,中国贵州茅台酒厂(集团)有限责任公司总经理助"
        "理、副总经理。现任中国贵州茅台酒厂(集团)有限责任公司党委委员,贵州茅台"
        "酒股份有限公司党委委员、副总经理。向平,男,1972年11月生,中共党员"
        ",研究生学历。曾任贵州茅台酒股份有限公司总经理助理,勾贮车间党委副书记、"
        "主任,生产管理部主任,贵州茅台集团营销有限公司党委书记、董事长,贵州茅台"
        "酒销售有限公司党委书记、董事长,中国贵州茅台酒厂(集团)有限责任公司副总"
        "经理。现任中国贵州茅台酒厂(集团)有限责任公司党委委员,贵州茅台酒股份有"
        "限公司党委委员、副总经理。钟正强,男,1971年12月生,中共党员,大学"
        "本科学历。曾任贵州茅台酒股份有限公司制酒十三车间主任兼支部副书记、总经理"
        "助理兼生产管理部主任。现任贵州茅台酒股份有限公司党委委员、副总经理。张旭"
        ",男,1974年1月生,中共党员,大学本科学历。曾任贵州茅台酒销售有限公"
        "司副经理兼销售二部经理,贵州茅台酱香酒营销有限公司党委副书记、书记、董事"
        "长、总经理。现任贵州茅台酒股份有限公司党委委员、副总经理,贵州茅台酒销售"
        "有限公司党委书记、董事长。余思明,男,1976年10月生,中共党员,大学"
        "本科学历,经济学学士,"
    ),
    5: (
        "5正高级会计师,注册会计师。曾任中国贵州茅台酒厂(集团)有限责任公司机关"
        "纪委委员、财务处副处长、审计处副处长、处长、审计监督部主任,贵州茅台酒股"
        "份有限公司审计部副主任、主任,贵州茅台酒厂(集团)置业投资发展有限公司董"
        "事,贵州遵义茅台机场有限责任公司董事。现任贵州茅台酒股份有限公司党委委员"
        "、财务总监、董事会秘书,贵州茅台集团财务有限公司党支部书记、董事长。公司"
        "董事、其他高级管理人员简历详见公司《第四届董事会2026年度第八次会议决"
        "议公告》(公告编号:临2026-017)、《关于职工董事选举结果的公告》"
        "(公告编号:临2026-024)。"
    ),
}
_REPORT_TEMPLATES = {
    1: (
        "贵州茅台酒股份有限公司2026年半年度报告1/110公司代码:60051"
        "9公司简称:贵州茅台贵州茅台酒股份有限公司2026年半年度报告"
    ),
    4: (
        "贵州茅台酒股份有限公司2026年半年度报告4/110第一节释义在本报告书"
        "中,除非文义另有所指,下列词语具有如下含义:常用词语释义证监会指中国证券"
        "监督管理委员会本公司、公司指贵州茅台酒股份有限公司报告期指{report"
        "_period_start}至{report_period_end}本报"
        "告指2026年半年度报告第二节公司简介和主要财务指标一、公司信息公司的中"
        "文名称贵州茅台酒股份有限公司公司的中文简称贵州茅台公司的外文名称Kwei"
        "chowMoutaiCo.,Ltd.公司的法定代表人陈华二、联系人和联系"
        "方式董事会秘书证券事务代表姓名余思明蔡聪应联系地址贵州省仁怀市茅台镇贵州"
        "省仁怀市茅台镇电话0851-223860020851-22386002传"
        "真0851-223861930851-22386193电子信箱mtdm@"
        "moutaichina.commtdm@moutaichina.com三"
        "、基本情况变更简介公司注册地址贵州省仁怀市茅台镇公司办公地址贵州省仁怀市"
        "茅台镇公司办公地址的邮政编码564501公司网址http://www.m"
        "outaichina.com/电子信箱mtdm@moutaichina."
        "com四、信息披露及备置地点变更情况简介公司选定的信息披露报纸名称《中国"
        "证券报》《上海证券报》登载半年度报告的网站地址http://www.ss"
        "e.com.cn/公司半年度报告备置地点公司董事会办公室五、公司股票简况"
        "股票种类股票上市交易所股票简称股票代码变更前股票简称A股上海证券交易所贵"
        "州茅台600519六、其他有关资料□适用√不适用"
    ),
    5: (
        "贵州茅台酒股份有限公司2026年半年度报告5/110七、公司主要会计数据"
        "和财务指标(一)主要会计数据单位:元币种:人民币主要会计数据本报告期(1"
        "-6月)上年同期本报告期比上年同期增减(%)营业收入90,703,260"
        ",964.4889,389,354,416.841.47利润总额61,4"
        "38,419,177.2962,778,000,766.82-2.13归"
        "属于上市公司股东的净利润44,516,880,421.8645,402,"
        "962,298.10-1.95归属于上市公司股东的扣除非经常性损益的净利"
        "润44,464,207,646.0145,390,247,623.82-"
        "2.04经营活动产生的现金流量净额70,690,750,119.0613"
        ",119,061,031.33438.84本报告期末上年度末本报告期末比"
        "上年度末增减(%)归属于上市公司股东的净资产251,253,594,41"
        "9.50244,637,811,032.182.70总资产309,050"
        ",784,569.31303,834,844,021.441.72期末总"
        "股本{main_table_period_end_total}{main"
        "_table_prior_total}-0.17(二)主要财务指标主要财"
        "务指标本报告期(1-6月)上年同期本报告期比上年同期增减(%)基本每股收"
        "益(元/股)35.5736.18-1.68稀释每股收益(元/股)35.5"
        "736.18-1.68扣除非经常性损益后的基本每股收益(元/股)35.5"
        "336.17-1.77加权平均净资产收益率(%)16.7517.89减少"
        "1.14个百分点扣除非经常性损益后的加权平均净资产收益率(%)16.74"
        "17.88减少1.14个百分点公司主要会计数据和财务指标的说明√适用□不"
        "适用经营活动产生的现金流量净额增加主要是本期公司控股子公司贵州茅台集团财"
        "务有限公司吸收集团公司成员单位存款增加及不可随时支取的同业存款减少。八、"
        "境内外会计准则下会计数据差异□适用√不适用九、非经常性损益项目和金额√适"
        "用□不适用单位:元币种:人民币非经常性损益项目金额附注(如适用)非流动性"
        "资产处置损益,包括已计提资产减值准备的冲销部分-1,864,170.69"
        "计入当期损益的政府补助,但与公司正常经营业务密切相关、符合国家政策规定、"
        "按照20,012,654.88"
    ),
    22: (
        "贵州茅台酒股份有限公司2026年半年度报告22/110第六节股份变动及股"
        "东情况一、股本变动情况(一)股份变动情况表1、股份变动情况表单位:股本次"
        "变动前本次变动增减(+,-)本次变动后数量比例(%)发行新股送股公积金转"
        "股其他小计数量比例(%)一、有限售条件股份1、国家持股2、国有法人持股3"
        "、其他内资持股其中:境内非国有法人持股境内自然人持股4、外资持股其中:境"
        "外法人持股境外自然人持股二、无限售条件流通股份{prior_total_"
        "shares}100-{reported_cancelled_share"
        "s}-{reported_cancelled_shares}{perio"
        "d_end_total_shares}1001、人民币普通股{prior"
        "_total_shares}100-{reported_cancelle"
        "d_shares}-{reported_cancelled_shares"
        "}{period_end_total_shares}1002、境内上市的"
        "外资股3、境外上市的外资股4、其他三、股份总数{prior_total_"
        "shares}100-{reported_cancelled_share"
        "s}-{reported_cancelled_shares}{perio"
        "d_end_total_shares}1002、股份变动情况说明√适用□"
        "不适用"
    ),
    23: (
        "贵州茅台酒股份有限公司2026年半年度报告23/110根据公司{refe"
        "renced_notice_published_on}披露的《贵州茅台关"
        "于回购股份实施结果暨股份变动的公告》(公告编号:临2026-021),公"
        "司累计回购股份{reported_cancelled_shares}股,"
        "并在中国证券登记结算有限责任公司上海分公司完成注销,公司股份总数由{pr"
        "ior_total_shares}股减少至{period_end_tot"
        "al_shares}股。3、报告期后到半年报披露日期间发生股份变动对每股"
        "收益、每股净资产等财务指标的影响(如有)□适用√不适用4、公司认为必要或"
        "证券监管机构要求披露的其他内容□适用√不适用(二)限售股份变动情况□适用"
        "√不适用二、股东情况(一)股东总数:截至报告期末普通股股东总数(户)29"
        "6,404(二)截至报告期末前十名股东、前十名流通股东(或无限售条件股东"
        ")持股情况表单位:股前十名股东持股情况(不含通过转融通出借股份)股东名称"
        "(全称)报告期内增减期末持股数量比例(%)持有有限售条件股份数量质押、标"
        "记或冻结情况股东性质股份状态数量中国贵州茅台酒厂(集团)有限责任公司68"
        "1,282,93554.50无国有法人贵州省国有资本运营有限责任公司56"
        ",996,7774.56未知国有法人香港中央结算有限公司-1,337,1"
        "8853,711,6564.30未知未知贵州茅台酒厂(集团)技术开发有限"
        "公司27,849,6882.23无国有法人中国人寿保险股份有限公司-传统"
        "-普通保险产品-005L-CT001沪2,915,0845,583,89"
        "70.45未知未知中国银行股份有限公司-招商中证白酒指数分级证券投资基金"
        "-260,4484,562,4590.36未知未知国丰兴华(北京)私募基"
        "金管理有限公司-鸿鹄志远(上海)私募投资基金有限公司4,073,8820"
        ".33未知未知华泰证券资管-华泰新启元FOF单一资产管理计划-华泰价值睿"
        "远单一资产管理计划70,4004,028,8520.32未知未知"
    ),
}

_TRANSLATE = str.maketrans({"（": "(", "）": ")", "：": ":", "，": ",", "－": "-", "／": "/"})
_PRINTED_SHARES = r"(?:[1-9][0-9]{0,2}(?:,[0-9]{3}){1,4}|[1-9][0-9]{0,15})"
_DATE = r"[0-9]{4}年[0-9]{1,2}月[0-9]{1,2}日"
_DATE_FIELDS = {
    "meeting_on",
    "published_on",
    "cancelled_on",
    "report_period_start",
    "report_period_end",
    "referenced_notice_published_on",
}
_MAIN_FIELDS = {"main_table_period_end_total", "main_table_prior_total"}


def _pattern(template):
    chunks, seen, offset = [], set(), 0
    for placeholder in re.finditer(r"\{([a-z_]+)\}", template):
        key = placeholder[1]
        chunks.append(re.escape(template[offset : placeholder.start()]))
        if key in seen:
            chunks.append(f"(?P={key})")
        else:
            kind = _DATE if key in _DATE_FIELDS else _PRINTED_SHARES
            if key in _MAIN_FIELDS:
                kind += r"\.00"
            chunks.append(f"(?P<{key}>{kind})")
            seen.add(key)
        offset = placeholder.end()
    chunks.append(re.escape(template[offset:]))
    return re.compile("".join(chunks))


_BOARD_PATTERNS = {number: _pattern(text) for number, text in _BOARD_TEMPLATES.items()}
_REPORT_PATTERNS = {number: _pattern(text) for number, text in _REPORT_TEMPLATES.items()}


def _source_day(value):
    match = re.fullmatch(r"([0-9]{4})年([0-9]{1,2})月([0-9]{1,2})日", value)
    if match is None:
        raise StockShareFactsRejected()
    return date(*(int(part) for part in match.groups()))


def _parse_pages(pages, patterns):
    if (
        type(pages) is not dict
        or set(pages) != set(patterns)
        or any(type(key) is not int for key in pages)
    ):
        raise StockShareFactsRejected()
    facts = {}
    for number, pattern in patterns.items():
        text = pages[number]
        if (
            type(text) is not str
            or not 0 < len(text) <= MAX_PAGE_CHARACTERS
            or any(
                (ord(char) < 32 and char not in "\r\n\t\f") or 127 <= ord(char) <= 159
                for char in text
            )
        ):
            raise StockShareFactsRejected()
        compact = re.sub(r"\s+", "", text.translate(_TRANSLATE))
        match = pattern.fullmatch(compact)
        if match is None:
            raise StockShareFactsRejected()
        for key, raw in match.groupdict().items():
            value = _source_day(raw) if key in _DATE_FIELDS else raw.replace(",", "")
            if key in facts and value != facts[key]:
                raise StockShareFactsRejected()
            facts[key] = value
    return facts


def parse_cancellation_confirmation(
    pages, *, url, document_sha256, document_size, received_at
) -> StockShareCancellationConfirmation:
    """025 alone dates actual cancellation; the registry filing remains unverified."""
    try:
        if type(url) is not str or url != BOARD_URL:
            raise StockShareFactsRejected()
        values = _parse_pages(pages, _BOARD_PATTERNS)
        return StockShareCancellationConfirmation(
            **values,
            document_url=url,
            document_sha256=document_sha256,
            document_size=document_size,
            received_at=received_at,
        )
    except Exception:
        raise StockShareFactsRejected() from None


def parse_report_shares(
    pages, *, url, document_sha256, document_size, received_at
) -> ReportedStockShares:
    """Explicit report-end shares, not a post-report change or conversion oracle.

    Page23's date is the cited021 notice's publication day. Page22's blank
    cells are not turned into zero actions. Page5's yuan table only provides
    a repeated-number check against the explicit share-unit table and prose.
    """
    try:
        if type(url) is not str or url != REPORT_URL:
            raise StockShareFactsRejected()
        values = _parse_pages(pages, _REPORT_PATTERNS)
        return ReportedStockShares(
            **values,
            prior_as_of=date(values["report_period_start"].year - 1, 12, 31),
            document_url=url,
            document_sha256=document_sha256,
            document_size=document_size,
            received_at=received_at,
        )
    except Exception:
        raise StockShareFactsRejected() from None


def match_share_facts(cancellation, report) -> MatchedStockShareFacts:
    """Revalidate actual nested instances; never trust shallow-frozen cached facts."""
    try:
        if (
            type(cancellation) is not StockShareCancellationConfirmation
            or type(report) is not ReportedStockShares
        ):
            raise StockShareFactsRejected()
        return MatchedStockShareFacts(cancellation=cancellation, report=report)
    except Exception:
        raise StockShareFactsRejected() from None
