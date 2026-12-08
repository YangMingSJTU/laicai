"""Self-contained selected-text fixtures; never a substitute for raw PDF admission."""

from copy import deepcopy
from datetime import date

import pytest

from laicai.market.providers.moutai_share_facts import (
    match_share_facts,
    parse_cancellation_confirmation,
    parse_report_shares,
)
from laicai.market.stock_share_fact_contract import (
    BOARD_URL,
    REPORT_URL,
    StockShareFactsRejected,
)

# Reviewed original text is embedded so normal CI never needs ignored PDFs.
BOARD = {
    1: (
        "1\n证券简称：贵州茅台 证券代码：600519 编号：临 2026－02"
        "5\n贵州茅台酒股份有限公司\n第五届董事会 2026 年度第一次会议\n决议"
        "公告\n本公司董事会及全体董事保证本公告内容不存在任何虚假记载、误导性陈述"
        "或者重\n大遗漏，并对其内容的真实性、准确性和完整性承担法律责任。\n一、董"
        "事会会议召开情况\n贵州茅台酒股份有限公司（以下简称“公司”）2025 年"
        "度股东会决议形\n成后，公司第五届董事会 2026 年度第一次会议（以下简"
        "称“会议”）在征得\n全体董事一致同意豁免会议通知期限的情况下，于 202"
        "6 年 6 月 11 日下午\n在茅台会议中心召开。会议应出席董事 7 人"
        "，实际亲自出席董事 7 人。经\n公司半数以上董事共同推举，会议由陈华主持"
        "。会议的召开符合《中华人\n民共和国公司法》等法律、行政法规和《公司章程》"
        "的规定。\n二、董事会会议审议情况\n（一）《关于选举董事长的议案》\n同意："
        "7 票；反对：0 票；弃权：0 票。议案获得通过。\n会议选举陈华为公司第"
        "五届董事会董事长。\n（二）《关于确定董事会专门委员会设置及组成人选的议案"
        "》\n同意：7 票；反对：0 票；弃权：0 票。议案获得通过。\n会议决定，"
        "由以下董事组成公司第五届董事会战略、审计、风险与合\n规管理、提名、薪酬与"
        "考核委员会。"
    ),
    2: (
        "2\n1.董事会战略委员会\n主任委员：陈 华\n委 员：王 莉、郭田勇、盛雷"
        "鸣、王 鑫、周 雪、韦 芳\n2.董事会审计委员会\n主任委员：王 鑫\n委 "
        "员：郭田勇、盛雷鸣\n3.董事会风险与合规管理委员会\n主任委员：王 莉\n委"
        " 员：盛雷鸣、王 鑫\n4.董事会提名委员会\n主任委员：盛雷鸣\n委 员：陈"
        " 华、郭田勇\n5.董事会薪酬与考核委员会\n主任委员：郭田勇\n委 员：王 "
        "鑫、周 雪\n（三）《关于聘任高级管理人员的议案》\n同意：7 票；反对：0"
        " 票；弃权：0 票。议案获得通过。\n会议决定，由王莉代行公司总经理职责，"
        "聘任涂华彬、向平、钟正强、\n张旭为公司副总经理，聘任余思明为公司财务总监"
        "、董事会秘书。\n公司董事会提名委员会对公司高级管理人员的任职资格进行了审"
        "查，\n同意将本议案提交董事会审议。公司董事会审计委员会也同意将聘任余思\n"
        "明为公司财务总监事宜提交董事会审议。\n（四）《关于聘任证券事务代表的议案"
        "》\n同意：7 票；反对：0 票；弃权：0 票。议案获得通过。"
    ),
    3: (
        "3\n会议决定，聘任蔡聪应为公司证券事务代表。\n（五）《关于聘任内部审计机"
        "构负责人的议案》\n同意：7 票；反对：0 票；弃权：0 票。议案获得通过"
        "。\n会议决定，聘任王凤为公司审计部部长。\n公司董事会审计委员会同意将本议"
        "案提交董事会审议。\n（六）《关于公司回购注销股份办理工商登记相关事宜的议"
        "案》\n同意：7 票；反对：0 票；弃权：0 票。议案获得通过。\n公司已于"
        " 2026 年 5 月 28 日在中国证券登记结算有限责任公司上海分\n公"
        "司注销了回购的股份 2,188,614 股，公司总股本由 1,252,2"
        "70,215 股调整为\n1,250,081,601 股。会议决定，根据股"
        "东会对董事会的授权，将《公司章程》\n相应条款中的公司注册资本修改为人民币"
        " 1,250,081,601 元，公司已发行的\n股份总数修改为 1,25"
        "0,081,601 股，其他可能涉及变动的资料及文件条款同\n步进行修改，"
        "并办理工商变更登记手续。\n特此公告。\n附件：人员简历\n贵州茅台酒股份有限"
        "公司董事会\n2026 年 6 月 12 日"
    ),
    4: (
        "4\n附件\n人员简历\n涂华彬，男，1975 年 6 月生，中共党员，工程硕"
        "士。曾任贵州茅台酒\n股份有限公司总经理助理、生产管理部主任、新车间筹备组"
        "组长、生产党\n支部书记，贵州茅台酒厂（集团）习酒有限责任公司党委副书记、"
        "副董事\n长、总经理，贵州茅台酒股份有限公司党委委员、副总经理，贵州茅台酒"
        "\n股份有限公司和义兴酒业分公司党委书记、总经理，中国贵州茅台酒厂（集\n团"
        "）有限责任公司总经理助理、副总经理。现任中国贵州茅台酒厂（集团）\n有限责"
        "任公司党委委员，贵州茅台酒股份有限公司党委委员、副总经理。\n向平，男，1"
        "972 年 11 月生，中共党员，研究生学历。曾任贵州茅台酒\n股份有限公"
        "司总经理助理，勾贮车间党委副书记、主任，生产管理部主任，\n贵州茅台集团营"
        "销有限公司党委书记、董事长，贵州茅台酒销售有限公司\n党委书记、董事长，中"
        "国贵州茅台酒厂（集团）有限责任公司副总经理。\n现任中国贵州茅台酒厂（集团"
        "）有限责任公司党委委员，贵州茅台酒股份\n有限公司党委委员、副总经理。\n钟"
        "正强，男，1971 年 12 月生，中共党员，大学本科学历。曾任贵州茅\n"
        "台酒股份有限公司制酒十三车间主任兼支部副书记、总经理助理兼生产管\n理部主"
        "任。现任贵州茅台酒股份有限公司党委委员、副总经理。\n张旭，男，1974 "
        "年 1 月生，中共党员，大学本科学历。曾任贵州茅台\n酒销售有限公司副经理"
        "兼销售二部经理，贵州茅台酱香酒营销有限公司党\n委副书记、书记、董事长、总"
        "经理。现任贵州茅台酒股份有限公司党委委\n员、副总经理，贵州茅台酒销售有限"
        "公司党委书记、董事长。\n余思明，男，1976 年 10 月生，中共党员，"
        "大学本科学历，经济学学士，"
    ),
    5: (
        "5\n正高级会计师，注册会计师。曾任中国贵州茅台酒厂（集团）有限责任公\n司"
        "机关纪委委员、财务处副处长、审计处副处长、处长、审计监督部主任，\n贵州茅"
        "台酒股份有限公司审计部副主任、主任，贵州茅台酒厂（集团）置\n业投资发展有"
        "限公司董事，贵州遵义茅台机场有限责任公司董事。现任贵\n州茅台酒股份有限公"
        "司党委委员、财务总监、董事会秘书，贵州茅台集团\n财务有限公司党支部书记、"
        "董事长。\n公司董事、其他高级管理人员简历详见公司《第四届董事会 2026"
        " 年度\n第八次会议决议公告》（公告编号：临 2026－017）、《关于职"
        "工董事选举\n结果的公告》（公告编号：临 2026－024）。"
    ),
}
REPORT = {
    1: (
        "贵州茅台酒股份有限公司2026年半年度报告\n1 / 110\n公司代码：6"
        "00519 公司简称：贵州茅台\n贵州茅台酒股份有限公司\n2026 年半年"
        "度报告"
    ),
    4: (
        "贵州茅台酒股份有限公司2026年半年度报告\n4 / 110\n第一节 释义"
        "\n在本报告书中，除非文义另有所指，下列词语具有如下含义：\n常用词语释义\n"
        "证监会 指 中国证券监督管理委员会\n本公司、公司 指 贵州茅台酒股份有限"
        "公司\n报告期 指 2026年 1月 1日至 2026年 6月 30 日\n"
        "本报告 指 2026年半年度报告\n第二节 公司简介和主要财务指标\n一、 "
        "公司信息\n公司的中文名称 贵州茅台酒股份有限公司\n公司的中文简称 贵州茅"
        "台\n公司的外文名称 Kweichow Moutai Co.,Ltd.\n公"
        "司的法定代表人 陈华\n二、 联系人和联系方式\n董事会秘书 证券事务代表\n"
        "姓名 余思明 蔡聪应\n联系地址 贵州省仁怀市茅台镇 贵州省仁怀市茅台镇\n"
        "电话 0851-22386002 0851-22386002\n传真 08"
        "51-22386193 0851-22386193\n电子信箱 mtdm@"
        "moutaichina.com mtdm@moutaichina.com"
        "\n三、 基本情况变更简介\n公司注册地址 贵州省仁怀市茅台镇\n公司办公地址"
        " 贵州省仁怀市茅台镇\n公司办公地址的邮政编码 564501\n公司网址 h"
        "ttp://www.moutaichina.com/\n电子信箱 mtdm"
        "@moutaichina.com\n四、 信息披露及备置地点变更情况简介\n"
        "公司选定的信息披露报纸名称 《中国证券报》《上海证券报》\n登载半年度报告"
        "的网站地址 http://www.sse.com.cn/\n公司半年度报告"
        "备置地点 公司董事会办公室\n五、 公司股票简况\n股票种类 股票上市交易所"
        " 股票简称 股票代码 变更前股票简称\nA股 上海证券交易所 贵州茅台 6"
        "00519\n六、 其他有关资料\n□适用 √不适用"
    ),
    5: (
        "贵州茅台酒股份有限公司2026年半年度报告\n5 / 110\n七、 公司主"
        "要会计数据和财务指标\n(一) 主要会计数据\n单位：元 币种：人民币\n主要"
        "会计数据 本报告期（1－6月） 上年同期 本报告期比上年同期增减(%)\n"
        "营业收入 90,703,260,964.48 89,389,354,41"
        "6.84 1.47\n利润总额 61,438,419,177.29 62,"
        "778,000,766.82 -2.13\n归属于上市公司股东的净利润 4"
        "4,516,880,421.86 45,402,962,298.10 -"
        "1.95\n归属于上市公司股东的扣除非经\n常性损益的净利润 44,464,"
        "207,646.01 45,390,247,623.82 -2.04\n经"
        "营活动产生的现金流量净额 70,690,750,119.06 13,11"
        "9,061,031.33 438.84\n本报告期末 上年度末\n本报告期末"
        "\n比上年度末\n增减(%)\n归属于上市公司股东的净资产 251,253,5"
        "94,419.50 244,637,811,032.18 2.70\n总资"
        "产 309,050,784,569.31 303,834,844,021"
        ".44 1.72\n期末总股本 1,250,081,601.00 1,25"
        "2,270,215.00 -0.17\n(二) 主要财务指标\n主要财务指标"
        " 本报告期（1－6月） 上年同期 本报告期比上年同期增减(%)\n基本每股"
        "收益（元／股） 35.57 36.18 -1.68\n稀释每股收益（元／股"
        "） 35.57 36.18 -1.68\n扣除非经常性损益后的基本每股收\n"
        "益（元／股） 35.53 36.17 -1.77\n加权平均净资产收益率（"
        "%） 16.75 17.89 减少1.14个百分点\n扣除非经常性损益后的"
        "加权平均净\n资产收益率（%） 16.74 17.88 减少1.14个百分"
        "点\n公司主要会计数据和财务指标的说明\n√适用 □不适用\n经营活动产生的现"
        "金流量净额增加主要是本期公司控股子公司贵州茅台集团财务有限公司吸\n收集团"
        "公司成员单位存款增加及不可随时支取的同业存款减少。\n八、 境内外会计准则"
        "下会计数据差异\n□适用 √不适用\n九、 非经常性损益项目和金额\n√适用 "
        "□不适用\n单位：元 币种：人民币\n非经常性损益项目 金额 附注（如适用）"
        "\n非流动性资产处置损益，包括已计提资产减\n值准备的冲销部分 -1,864"
        ",170.69\n计入当期损益的政府补助，但与公司正常经\n营业务密切相关、"
        "符合国家政策规定、按照 20,012,654.88"
    ),
    22: (
        "贵州茅台酒股份有限公司2026年半年度报告\n22 / 110\n第六节 股"
        "份变动及股东情况\n一、股本变动情况\n(一) 股份变动情况表\n1、 股份变"
        "动情况表\n单位：股\n本次变动前 本次变动增减（+，-） 本次变动后\n数量"
        "\n比\n例\n(%)\n发\n行\n新\n股\n送\n股\n公\n积\n金\n转\n股\n其他 小计"
        " 数量\n比\n例\n(%)\n一、有限售\n条件股份\n1、国家持\n股\n2、国有法"
        "\n人持股\n3、其他内\n资持股\n其中：境内\n非国有法人\n持股\n境内\n自然人"
        "持股\n4、外资持\n股\n其中：境外\n法人持股\n境外\n自然人持股\n二、无限售"
        "\n条件流通股\n份\n1,252,270,215 100 -2,188,61"
        "4 -2,188,614 1,250,081,601 100\n1、人民币"
        "\n普通股 1,252,270,215 100 -2,188,614 -2"
        ",188,614 1,250,081,601 100\n2、境内上\n市的外"
        "资股\n3、境外上\n市的外资股\n4、其他\n三、股份总\n数 1,252,27"
        "0,215 100 -2,188,614 -2,188,614 1,25"
        "0,081,601 100\n2、 股份变动情况说明\n√适用 □不适用"
    ),
    23: (
        "贵州茅台酒股份有限公司2026年半年度报告\n23 / 110\n根据公司 "
        "2026 年 5月 28 日披露的《贵州茅台关于回购股份实施结果暨股份变"
        "动的公告》（公\n告编号：临 2026-021），公司累计回购股份 2,1"
        "88,614 股，并在中国证券登记结算有限责任公司\n上海分公司完成注销，"
        "公司股份总数由 1,252,270,215 股减少至 1,250,081"
        ",601 股。\n3、 报告期后到半年报披露日期间发生股份变动对每股收益、"
        "每股净资产等财务指标的影响（如\n有）\n□适用 √不适用\n4、 公司认为必"
        "要或证券监管机构要求披露的其他内容\n□适用 √不适用\n(二) 限售股份变"
        "动情况\n□适用 √不适用\n二、股东情况\n(一) 股东总数：\n截至报告期末"
        "普通股股东总数(户) 296,404\n(二) 截至报告期末前十名股东、前"
        "十名流通股东（或无限售条件股东）持股情况表\n单位：股\n前十名股东持股情况"
        "（不含通过转融通出借股份）\n股东名称\n（全称）\n报告期内增\n减\n期末持股"
        "数\n量\n比例\n(%)\n持有有限\n售条件股\n份数量\n质押、标记或冻\n结情况"
        " 股东性质股份状态 数量\n中国贵州茅台酒厂（集\n团）有限责任公司 681"
        ",282,935 54.50 无 国有法人\n贵州省国有资本运营有限\n责任"
        "公司 56,996,777 4.56 未知 国有法人\n香港中央结算有限公"
        "司 -1,337,188 53,711,656 4.30 未知 未知\n贵"
        "州茅台酒厂（集团）技\n术开发有限公司 27,849,688 2.23 无"
        " 国有法人\n中国人寿保险股份有限公\n司－传统－普通保险产品\n－005L－"
        "CT001 沪\n2,915,084 5,583,897 0.45 未知 "
        "未知\n中国银行股份有限公司－\n招商中证白酒指数分级证\n券投资基金\n-26"
        "0,448 4,562,459 0.36 未知 未知\n国丰兴华（北京）私"
        "募基\n金管理有限公司－鸿鹄志\n远（上海）私募投资基金\n有限公司\n4,07"
        "3,882 0.33 未知 未知\n华泰证券资管－华泰新启\n元 FOF 单"
        "一资产管理计划\n－华泰价值睿远单一资产\n管理计划\n70,400 4,02"
        "8,852 0.32 未知 未知"
    ),
}


def metadata(kind):
    return dict(
        url=BOARD_URL if kind == "board" else REPORT_URL,
        document_sha256="a" * 64,
        document_size=1000,
        received_at="2026-10-26T13:35:13.1234567+00:00",
    )


def parse(kind, pages=None, **updates):
    parser = parse_cancellation_confirmation if kind == "board" else parse_report_shares
    values = metadata(kind) | updates
    return parser(
        deepcopy(BOARD if kind == "board" else REPORT) if pages is None else pages, **values
    )


def test_original_selected_text_matches_explicit_shares_and_distinct_date_roles():
    board, report = parse("board"), parse("interim")
    result = match_share_facts(board, report)
    assert board.prior_total_shares == report.prior_total_shares == "1252270215"
    assert board.cancelled_shares == report.reported_cancelled_shares == "2188614"
    assert board.result_total_shares == report.period_end_total_shares == "1250081601"
    assert board.cancelled_on == date(2026, 5, 28)
    assert board.meeting_on == date(2026, 6, 11)
    assert board.published_on == date(2026, 6, 12)
    assert report.referenced_notice_published_on == date(2026, 5, 28)
    assert report.cancelled_on is report.document_published_on is None
    assert report.prior_as_of == date(2025, 12, 31)
    assert report.report_period_end == date(2026, 6, 30)
    assert report.main_table_period_end_total == "1250081601.00"
    assert result.purpose == "display_only"
    assert board.registration_completion == report.share_history_coverage == "unverified"
    assert result.holder_conversion_coverage == "unverified"
    for fact in (board, report, result):
        assert not any(
            key in fact.model_dump()
            for key in (
                "market_cap_cny",
                "yield_ttm",
                "conversion_ratio",
                "payment_status",
                "new_shares",
            )
        )


def test_quantities_are_extracted_not_hardcoded_and_cross_source_formulas_hold():
    board = {
        key: value.replace("1,252,270,215", "1,252,270,225").replace(
            "1,250,081,601", "1,250,081,611"
        )
        for key, value in BOARD.items()
    }
    report = {
        key: value.replace("1,252,270,215", "1,252,270,225").replace(
            "1,250,081,601", "1,250,081,611"
        )
        for key, value in REPORT.items()
    }
    result = match_share_facts(parse("board", board), parse("interim", report))
    assert result.report.period_end_total_shares == "1250081611"
    assert result.cancellation.prior_total_shares == "1252270225"


@pytest.mark.parametrize("kind", ["board", "interim"])
def test_reviewed_whitespace_and_integer_grouping_do_not_change_quantities(kind):
    originals = BOARD if kind == "board" else REPORT
    pages = {
        key: value.replace("\n", "\r\n\t").replace("1,250,081,601", "1250081601")
        for key, value in originals.items()
    }
    assert parse(kind, pages).model_dump() == parse(kind).model_dump()


BAD_CHANGES = [
    ("board", 3, "公司已于", "公司预计于"),
    ("board", 3, "公司注销了", "公司拟注销"),
    ("board", 3, "股调整为", "万股调整为"),
    ("board", 3, "2026 年 5 月 28 日", "2026 年 6 月 12 日"),
    ("board", 3, "2026 年 6 月 12 日", "2026 年 6 月 13 日"),
    ("board", 1, "2026 年 6 月 11 日", "2026 年 6 月 13 日"),
    ("board", 3, "并办理工商变更登记手续", "已完成工商变更登记手续"),
    ("interim", 22, "单位：股", "单位：万股"),
    ("interim", 5, "单位：元", "单位：股"),
    ("interim", 5, "1,250,081,601.00", "1,250,081,601.01"),
    ("interim", 22, "三、股份总\n数", "三、普通股总\n数"),
    ("interim", 22, "其他 小计 数量", "小计 其他 数量"),
    ("interim", 22, "公\n积\n金\n转\n股", "公\n积\n金\n转\n股0"),
    ("interim", 22, " 100 ", " 99.99 "),
    ("interim", 23, "完成注销", "拟完成注销"),
    ("interim", 23, "2026 年 5月 28 日", "2026 年 5月 29 日"),
    ("interim", 4, "2026年 6月 30 日", "2026年 7月 1 日"),
    ("interim", 4, "2026年 1月 1日", "2025年 1月 1日"),
    ("interim", 23, "□适用 √不适用", "√适用 □不适用"),
    ("interim", 23, "公司股份总数由", "公司现行股份总数为"),
]


@pytest.mark.parametrize("kind,page,old,new", BAD_CHANGES)
def test_proposed_unknown_units_dates_structure_or_extra_meaning_reject(kind, page, old, new):
    pages = deepcopy(BOARD if kind == "board" else REPORT)
    assert old in pages[page]
    pages[page] = pages[page].replace(old, new, 1)
    with pytest.raises(StockShareFactsRejected, match="^STOCK_SHARE_FACTS_REJECTED$"):
        parse(kind, pages)


REPEATED_FIELDS = [
    (kind, page, token, match)
    for kind, originals in (("board", BOARD), ("interim", REPORT))
    for page, text in originals.items()
    for token in ("1,252,270,215", "2,188,614", "1,250,081,601")
    for match in range(text.count(token))
]


@pytest.mark.parametrize("kind,page,token,occurrence", REPEATED_FIELDS)
def test_every_single_inconsistent_printed_share_value_rejects(kind, page, token, occurrence):
    pages = deepcopy(BOARD if kind == "board" else REPORT)
    offset = 0
    for _ in range(occurrence + 1):
        start = pages[page].index(token, offset)
        offset = start + len(token)
    pages[page] = (
        pages[page][:start]
        + str(int(token.replace(",", "")) + 1)
        + pages[page][start + len(token) :]
    )
    with pytest.raises(StockShareFactsRejected):
        parse(kind, pages)


@pytest.mark.parametrize("kind", ["board", "interim"])
@pytest.mark.parametrize("extra", ["附加：另有送股。", "\x00", "\u200b", " " * 20001])
def test_hidden_or_appended_material_and_oversized_whitespace_reject(kind, extra):
    pages = deepcopy(BOARD if kind == "board" else REPORT)
    pages[next(iter(pages))] += extra
    with pytest.raises(StockShareFactsRejected):
        parse(kind, pages)


@pytest.mark.parametrize("kind", ["board", "interim"])
@pytest.mark.parametrize("codepoint", [0, 31, 127, 128, 133, 159])
def test_c0_del_and_c1_controls_cannot_be_silently_erased_by_whitespace_normalization(
    kind, codepoint
):
    pages = deepcopy(BOARD if kind == "board" else REPORT)
    pages[1] += chr(codepoint)
    with pytest.raises(StockShareFactsRejected):
        parse(kind, pages)


@pytest.mark.parametrize("kind", ["board", "interim"])
def test_only_the_reviewed_layout_control_whitelist_is_accepted(kind):
    pages = {
        key: value + "\r\n\t\f" for key, value in (BOARD if kind == "board" else REPORT).items()
    }
    assert parse(kind, pages).model_dump() == parse(kind).model_dump()


@pytest.mark.parametrize("kind", ["board", "interim"])
def test_exact_page_identity_and_types_are_required(kind):
    original = BOARD if kind == "board" else REPORT
    for pages in (
        None,
        [],
        {},
        {str(key): value for key, value in original.items()},
        {**original, 99: "unknown"},
    ):
        if pages is None:
            parser = parse_cancellation_confirmation if kind == "board" else parse_report_shares
            with pytest.raises(StockShareFactsRejected):
                parser(None, **metadata(kind))
        else:
            with pytest.raises(StockShareFactsRejected):
                parse(kind, pages)
    pages = deepcopy(original)
    pages[True] = pages.pop(1)
    with pytest.raises(StockShareFactsRejected):
        parse(kind, pages)
    pages = deepcopy(original)
    pages[1] = pages[1].replace("600519", "600518")
    with pytest.raises(StockShareFactsRejected):
        parse(kind, pages)


@pytest.mark.parametrize("kind", ["board", "interim"])
@pytest.mark.parametrize(
    "changes",
    [
        {"url": "https://example.com/600519.pdf"},
        {"url": None},
        {"document_sha256": "A" * 64},
        {"document_size": True},
        {"document_size": 0},
        {"received_at": "2026-10-26T13:35:13+08:00"},
    ],
)
def test_metadata_is_admitted_not_overridden_by_page_text(kind, changes):
    with pytest.raises(StockShareFactsRejected):
        parse(kind, **changes)


def test_match_rechecks_actual_nested_instance_fields_and_does_not_trust_model_copy():
    board, report = parse("board"), parse("interim")
    dirty = report.model_copy(update={"period_end_total_shares": "1250081602"})
    with pytest.raises(StockShareFactsRejected):
        match_share_facts(board, dirty)
    dirty = board.model_copy(update={"source_permission": True})
    with pytest.raises(StockShareFactsRejected):
        match_share_facts(dirty, report)
    with pytest.raises(StockShareFactsRejected):
        match_share_facts(report, board)
