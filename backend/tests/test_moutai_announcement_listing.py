from dataclasses import replace
from datetime import date
from hashlib import sha256
from html import escape

import pytest

from laicai.market.providers.moutai_announcement_listing import (
    PAGE_ID,
    STATIC_PAGES,
    ListingRejected,
    canonical_listing_url,
    parse_listing_page,
    validate_two_rounds,
)

ORIGIN = "https://www.moutaichina.com"
DIRECTORY = "/mtgf/tzzgx/gsgg/"
MODULE = "d3f80281d91e4ca09af0acfdd6fba4f4"
RECEIPT = "2026-10-23T02:00:00.1234567Z"
LATER_RECEIPT = "2026-10-23T03:00:00.1234567+00:00"


def row(number, *, published="2026-06-01", uploaded="2026-06-05 17:59:05", title=None):
    identity = f"{number:032x}"
    title = title or f"合成公告{number}"
    return (
        '<li class="clearfix"><a '
        f'href="/mtgf/articleFileDir/2026-06/05/{identity}.pdf" '
        f'title="{escape(title, quote=True)}" '
        f'aisite-article-file="mtgf,{identity},{uploaded}">{escape(title)}</a>'
        f"<span>{published}</span></li>"
    )


def html(page=1, total=16, *, rows=None, extra=""):
    pages = (total + 14) // 15
    count = min(15, total - (page - 1) * 15)
    body = "".join(row((page - 1) * 15 + index + 1) for index in range(count))
    if rows is not None:
        body = rows
    return (
        "<html><head><title>公司公告</title></head><body>"
        f'{extra}<div class="conW2" opentype="page"><div class="newsListgg">'
        f'<ul>{body}</ul><div class="mt_fye">'
        '<div class="mt_page"><span>'
        f'共<b>{total}</b>条记录 第 <font color="cb9a4d"><b>{page}</b></font> /'
        f'<b>{pages}</b>页</span></div><div class="mt_wrap">'
        f'<font class="NormalRed">{page}</font><b>15条/页</b></div>'
        '<div class="mt_page"><span>前往</span>'
        f'<input class="easysite-page-text" value="{page}"></div></div>'
        f'<input type="hidden" name="article_paging_list_hidden" moduleid="{MODULE}" '
        f'modulekey="{MODULE}" totalpage="{pages}"></div></div></body></html>'
    ).encode()


def parse(page=1, total=16, *, raw=None, **changes):
    source = ORIGIN + DIRECTORY + ("index.html" if page == 1 else f"d3f80281-{page}.html")
    arguments = {"source_url": source, "expected_page": page, "received_at": RECEIPT}
    return parse_listing_page(html(page, total) if raw is None else raw, **(arguments | changes))


def rounds(total=16):
    first = tuple(parse(page, total) for page in range(1, (total + 14) // 15 + 1))
    second = tuple(
        parse(
            page,
            total,
            raw=html(page, total, extra="<!--second round-->"),
            received_at=LATER_RECEIPT,
        )
        for page in range(1, len(first) + 1)
    )
    return first, second


def test_parse_keeps_public_day_and_cms_clock_separate_and_original_receipt_precision():
    page = parse()
    assert (page.page, page.total_records, page.total_pages, page.page_size) == (1, 16, 2, 15)
    assert len(page.rows) == 15
    first = page.rows[0]
    assert first.article_id == "0" * 31 + "1"
    assert (
        first.document_url
        == ORIGIN + "/mtgf/articleFileDir/2026-06/05/" + first.article_id + ".pdf"
    )
    assert first.title == first.body_title == "合成公告1"
    assert first.published_on == date(2026, 6, 1)
    assert first.cms_uploaded_local == "2026-06-05 17:59:05"
    assert page.received_at == RECEIPT
    assert page.raw_size == len(html()) and page.raw_sha256 == sha256(html()).hexdigest()
    assert not hasattr(first, "available_at")


def test_page_one_alias_and_final_remainder_are_admitted():
    assert parse(source_url=ORIGIN + DIRECTORY + "d3f80281-1.html").page == 1
    assert len(parse(2).rows) == 1


def test_navigation_script_and_foreign_links_outside_exact_container_are_not_rows():
    extra = '<nav><a href="https://other.example/x.pdf">外部</a></nav><script>fetch("/x")</script>'
    assert len(parse(raw=html(extra=extra)).rows) == 15


def test_two_rounds_preserve_all_rows_and_each_original_page_receipt_not_only_hashes():
    first, second = rounds()
    result = validate_two_rounds(first, second)
    assert result.enumeration_status == "two_stable_rounds"
    assert (result.total_records, result.total_pages, len(result.rows)) == (16, 2, 16)
    assert result.round_one == first and result.round_two == second
    assert result.round_one[0].received_at == RECEIPT
    assert result.round_two[0].received_at == LATER_RECEIPT
    assert first[0].raw_sha256 != second[0].raw_sha256
    assert not hasattr(result, "economic_complete") and not hasattr(result, "implemented")


def test_same_day_distinct_records_are_not_economically_deduplicated():
    first, second = rounds()
    assert len({record.published_on for record in validate_two_rounds(first, second).rows}) == 1
    assert len(validate_two_rounds(first, second).rows) == 16


def test_maximum_40_pages_and_600_rows_is_supported():
    result = validate_two_rounds(*rounds(600))
    assert result.total_pages == 40 and len(result.rows) == 600


@pytest.mark.parametrize(
    "raw",
    [b"", "not bytes", b"\xff", b"x" * (128 * 1024 + 1), b"\x00"],
    ids=["empty", "not-bytes", "bad-utf8", "oversize", "nul"],
)
def test_invalid_bounded_utf8_input_rejects(raw):
    with pytest.raises(ListingRejected):
        parse(raw=raw)


@pytest.mark.parametrize(
    "changes",
    [
        {"expected_page": True},
        {"expected_page": 0},
        {"expected_page": 41},
        {"received_at": "2026-02-30T00:00:00Z"},
        {"received_at": "2026-10-23T00:00:00"},
    ],
)
def test_invalid_page_or_receipt_rejects_without_truncation(changes):
    with pytest.raises(ListingRejected):
        parse(**changes)


@pytest.mark.parametrize(
    "source",
    [
        "http://www.moutaichina.com" + DIRECTORY + "index.html",
        "https://other.example" + DIRECTORY + "index.html",
        ORIGIN + DIRECTORY + "index.html?x=1",
        ORIGIN + DIRECTORY + "index.html#x",
        ORIGIN + DIRECTORY + "d3f80281-01.html",
        ORIGIN + DIRECTORY + "d3f80281-2.html",
        "https://user@www.moutaichina.com" + DIRECTORY + "index.html",
    ],
)
def test_source_url_is_exact_fixed_origin_and_matches_requested_page(source):
    with pytest.raises(ListingRejected):
        parse(source_url=source)


@pytest.mark.parametrize(
    "before,after",
    [
        ('class="conW2"', 'class="other"'),
        ("<ul>", "<ul><ul>"),
        ('class="newsListgg"', 'class="newsListgg" class="newsListgg"'),
        ('<li class="clearfix">', '<li class="clearfix"><script>x</script>'),
        (
            "</body>",
            '<div class="conW2" opentype="page"><div class="newsListgg"></div></div></body>',
        ),
        ("<b>15条/页</b>", "<b>20条/页</b>"),
        ('totalpage="2"', 'totalpage="3"'),
        ("<b>16</b>", "<b>15</b>"),
        ('class="NormalRed">1', 'class="NormalRed">2'),
        ('class="easysite-page-text" value="1"', 'class="easysite-page-text" value="2"'),
        ('modulekey="' + MODULE + '"', 'modulekey="other"'),
    ],
)
def test_exact_structure_and_pagination_witnesses_must_agree(before, after):
    with pytest.raises(ListingRejected):
        parse(raw=html().replace(before.encode(), after.encode(), 1))


@pytest.mark.parametrize(
    "before,after",
    [
        ('href="/mtgf/', 'href="https://other.example/mtgf/'),
        ("/00000000000000000000000000000001.pdf", "/00000000000000000000000000000002.pdf"),
        ("mtgf,00000000000000000000000000000001,", "other,00000000000000000000000000000001,"),
        ("2026-06-05 17:59:05", "2026-02-30 17:59:05"),
        ("<span>2026-06-01</span>", "<span>2026-02-30</span>"),
        ('title="合成公告1"', 'title="不相同"'),
        ('title="合成公告1"', 'title="' + "长" * 301 + '"'),
        ("<span>2026-06-01</span>", "<span>2026-06-01</span><span>2026-06-01</span>"),
    ],
)
def test_each_row_is_strict_and_cross_bound_to_its_own_identity_and_title(before, after):
    with pytest.raises(ListingRejected):
        parse(raw=html().replace(before.encode(), after.encode(), 1))


@pytest.mark.parametrize(
    "extra",
    [
        '<i x="' + "a" * 2049 + '"></i>',
        "<i></i>" * 5001,
        "<div>" * 65 + "</div>" * 65,
    ],
    ids=["long-attribute", "too-many-nodes", "too-deep"],
)
def test_global_html_complexity_is_bounded_even_outside_listing(extra):
    with pytest.raises(ListingRejected):
        parse(raw=html(extra=extra))


def test_64_real_element_depth_is_allowed_excluding_parser_document_root():
    extra = "<div>" * 62 + "</div>" * 62  # html + body + 62 nested divs.
    assert len(parse(raw=html(extra=extra)).rows) == 15


def test_attribute_limit_accepts_2048_characters_without_using_the_attribute():
    assert len(parse(raw=html(extra='<i x="' + "a" * 2048 + '"></i>')).rows) == 15


def test_html_byte_limit_is_inclusive_and_still_hashes_original_bytes():
    base = html(extra="<!---->")
    raw = html(extra="<!--" + "x" * (128 * 1024 - len(base)) + "-->")
    assert len(raw) == 128 * 1024
    assert parse(raw=raw).raw_sha256 == sha256(raw).hexdigest()


def test_300_character_title_is_allowed_without_truncation():
    body = row(1, title="长" * 300) + "".join(row(i) for i in range(2, 16))
    assert parse(raw=html(rows=body)).rows[0].title == "长" * 300


def test_duplicate_record_within_one_page_rejects_without_deduplication():
    body = row(1) + row(1) + "".join(row(i) for i in range(3, 16))
    with pytest.raises(ListingRejected):
        parse(raw=html(rows=body))


@pytest.mark.parametrize(
    "path",
    [
        "/mtgf/attachDir/2026/06/2026060517590559014.pdf",
        "/mtgf/articleFileDir/2026-06/05/00000000000000000000000000000001.pdf?x=1",
    ],
)
def test_unobserved_pdf_path_templates_and_queries_are_not_admitted(path):
    original = "/mtgf/articleFileDir/2026-06/05/00000000000000000000000000000001.pdf"
    with pytest.raises(ListingRejected):
        parse(raw=html().replace(original.encode(), path.encode(), 1))


def test_missing_or_extra_rows_and_zero_unobserved_template_reject():
    for raw in (html(rows=row(1)), html(rows="".join(row(i) for i in range(1, 17))), html(total=0)):
        with pytest.raises(ListingRejected):
            parse(raw=raw)


def test_descending_dates_are_checked_within_page_not_sorted_into_acceptance():
    body = row(1, published="2026-06-01") + row(2, published="2026-06-02")
    with pytest.raises(ListingRejected):
        parse(total=2, raw=html(total=2, rows=body))


@pytest.mark.parametrize(
    "mutation", ["missing", "reordered", "duplicate", "metadata", "changed", "ascending"]
)
def test_full_rounds_reject_partial_changed_or_ambiguous_enumeration(mutation):
    first, second = rounds()
    if mutation == "missing":
        first = first[:1]
    elif mutation == "reordered":
        first = tuple(reversed(first))
    elif mutation == "duplicate":
        bad = replace(first[1], rows=(first[0].rows[0],))
        first = first[:1] + (bad,)
    elif mutation == "metadata":
        first = first[:1] + (replace(first[1], total_records=17),)
    elif mutation == "changed":
        changed_row = replace(second[1].rows[0], title="改变", body_title="改变")
        second = second[:1] + (replace(second[1], rows=(changed_row,)),)
    else:
        later = replace(first[1].rows[0], published_on=date(2026, 6, 2))
        first = first[:1] + (replace(first[1], rows=(later,)),)
    with pytest.raises(ListingRejected):
        validate_two_rounds(first, second)


def test_round_inputs_reject_empty_generators_and_forged_receipt_fields():
    first, second = rounds()
    for bad in ((), iter(first), first * 21, (replace(first[0], raw_sha256="x"), first[1])):
        with pytest.raises(ListingRejected):
            validate_two_rounds(bad, second)


@pytest.mark.parametrize(
    "case", ["reuse", "reverse", "same-instant-other-spelling", "fraction-padding", "overlap"]
)
def test_two_rounds_require_new_strictly_later_receipts_not_reused_evidence(case):
    first, second = rounds()
    if case == "reuse":
        second = first
    elif case == "reverse":
        first, second = second, first
    elif case == "same-instant-other-spelling":
        second = tuple(replace(page, received_at=RECEIPT.replace("Z", "+00:00")) for page in first)
    elif case == "fraction-padding":
        first = tuple(replace(page, received_at="2026-10-23T02:00:00.1Z") for page in first)
        second = tuple(
            replace(page, received_at="2026-10-23T02:00:00.1000000+00:00") for page in second
        )
    else:
        second = (replace(second[0], received_at=first[-1].received_at),) + second[1:]
    with pytest.raises(ListingRejected):
        validate_two_rounds(first, second)


def test_100ns_later_cross_utc_spelling_is_admitted_without_microsecond_truncation():
    first, second = rounds()
    second = tuple(
        replace(page, received_at="2026-10-23T02:00:00.1234568+00:00") for page in second
    )
    result = validate_two_rounds(first, second)
    assert result.round_one[-1].received_at == RECEIPT
    assert result.round_two[0].received_at == "2026-10-23T02:00:00.1234568+00:00"


@pytest.mark.parametrize("which_round", [0, 1])
def test_each_round_rejects_a_100ns_backward_receipt_even_with_correct_page_order(which_round):
    first, second = rounds()
    selected = first if which_round == 0 else second
    head = "2026-10-23T02:00:00.1234568Z" if which_round == 0 else "2026-10-23T03:00:00.1234568Z"
    tail = head.replace(".1234568Z", ".1234567+00:00")
    changed = (replace(selected[0], received_at=head), replace(selected[1], received_at=tail))
    with pytest.raises(ListingRejected):
        validate_two_rounds(
            changed if which_round == 0 else first, changed if which_round == 1 else second
        )


def test_fresh_later_receipts_can_have_identical_page_bytes():
    first, _second = rounds()
    second = tuple(replace(page, received_at=LATER_RECEIPT) for page in first)
    assert validate_two_rounds(first, second).round_two[0].raw_sha256 == first[0].raw_sha256


@pytest.mark.parametrize(
    "spill",
    [
        '<a aisite-article-file="mtgf,000000000000000000000000000000ff,'
        '2026-06-05 17:59:05">外溢</a>',
        '<a istitle="true">外溢</a>',
        '<li class="clearfix">外溢</li>',
        row(1),
    ],
    ids=["metadata-anchor", "title-anchor", "row-shape", "duplicate-row"],
)
def test_listing_announcement_shapes_cannot_spill_outside_the_unique_direct_ul(spill):
    raw = html().replace(b"</ul>", b"</ul>" + spill.encode(), 1)
    with pytest.raises(ListingRejected):
        parse(raw=raw)


def test_footer_nonannouncement_navigation_is_not_mistaken_for_spilled_rows():
    navigation = '<a title="下一页" onclick="unknownFunction()">下一页</a>'
    raw = html().replace(
        b'<div class="mt_wrap">', b'<div class="mt_wrap">' + navigation.encode(), 1
    )
    assert len(parse(raw=raw).rows) == 15


def test_future_displayed_publication_day_rejects_even_with_valid_cms_date():
    body = "".join(row(index, published="2026-10-24") for index in range(1, 16))
    with pytest.raises(ListingRejected):
        parse(raw=html(rows=body))


def test_beijing_publication_day_uses_the_receipt_local_day_not_utc_or_cms_clock():
    with pytest.raises(ListingRejected):
        parse(received_at="2026-05-31T15:59:59.9999999Z")
    assert parse(received_at="2026-05-31T16:00:00.0000000+00:00").rows[0].published_on == date(
        2026, 6, 1
    )


def test_model_revalidation_rejects_a_future_publication_day():
    first, second = rounds()
    future = tuple(replace(item, published_on=date(2026, 10, 24)) for item in first[0].rows)
    changed = (replace(first[0], rows=future), first[1])
    changed_second = (replace(second[0], rows=future), second[1])
    with pytest.raises(ListingRejected):
        validate_two_rounds(changed, changed_second)


@pytest.mark.parametrize("case", ["subclass", "uppercase"])
def test_model_article_id_is_strict_lowercase_32_hex(case):
    class NotExactString(str):
        pass

    first, second = rounds()
    original = first[1].rows[0]
    identity = (
        NotExactString(original.article_id)
        if case == "subclass"
        else "ABCDEF" + original.article_id[6:]
    )
    changed_row = replace(original, article_id=identity)
    changed = first[:1] + (replace(first[1], rows=(changed_row,)),)
    with pytest.raises(ListingRejected):
        validate_two_rounds(changed, second)


@pytest.mark.parametrize("body_title", [" 合成公告16 ", "合成公告16\n"])
def test_model_body_title_must_already_equal_the_canonical_title_without_whitespace_bypass(
    body_title,
):
    first, second = rounds()
    changed_row = replace(first[1].rows[0], body_title=body_title)
    changed = first[:1] + (replace(first[1], rows=(changed_row,)),)
    changed_second = second[:1] + (replace(second[1], rows=(changed_row,)),)
    with pytest.raises(ListingRejected):
        validate_two_rounds(changed, changed_second)


def test_cms_clock_stays_unzoned_and_is_not_a_public_receipt_clock():
    body = "".join(row(index, uploaded="2099-12-31 23:59:59") for index in range(1, 16))
    assert parse(raw=html(rows=body)).rows[0].cms_uploaded_local == "2099-12-31 23:59:59"


def test_observed_navigation_uses_first_five_static_pages_then_the_exact_cms_query():
    assert PAGE_ID == "8a51d0c91f574816b3500fbb636f283a" and STATIC_PAGES == 5
    assert canonical_listing_url(1) == ORIGIN + DIRECTORY + "index.html"
    for page in (2, 5):
        assert canonical_listing_url(page) == ORIGIN + DIRECTORY + f"d3f80281-{page}.html"
    for page in (6, 25, 40):
        assert canonical_listing_url(page) == (
            ORIGIN + f"/eportal/ui?pageId={PAGE_ID}&currentPage={page}"
            f"&moduleId={MODULE}&staticRequest=yes"
        )


@pytest.mark.parametrize("page", [True, False, 0, -1, 41, 1.0, "6", None])
def test_canonical_navigation_refuses_nonexact_or_out_of_bounds_pages(page):
    with pytest.raises(ListingRejected, match="^MOUTAI_LISTING_SOURCE_INVALID$"):
        canonical_listing_url(page)


@pytest.mark.parametrize("page,total", [(6, 90), (25, 375), (40, 600)])
def test_cms_navigation_has_the_same_strict_page_metadata_as_static_inputs(page, total):
    assert parse(page, total, source_url=canonical_listing_url(page)).page == page
    # The pure parser retains its original static-input semantics. Only normal
    # collection's canonical URL builder selects the observed CMS navigation.
    assert parse(page, total).page == page


@pytest.mark.parametrize(
    "change",
    [
        lambda url: url.replace("currentPage=6", "currentPage=5"),
        lambda url: url.replace("currentPage=6", "currentPage=06"),
        lambda url: url.replace("currentPage=6", "currentPage=41"),
        lambda url: url + "&currentPage=6",
        lambda url: url + "&extra=1",
        lambda url: url + "#fragment",
        lambda url: url.replace("https://", "http://"),
        lambda url: url.replace("www.moutaichina.com", "other.invalid"),
        lambda url: url.replace("www.moutaichina.com", "user@www.moutaichina.com"),
        lambda url: url.replace("&staticRequest=yes", "&staticRequest=true"),
        lambda url: url.replace("&staticRequest=yes", ""),
        lambda url: url.replace("pageId=" + PAGE_ID, "pageId=" + "f" * 32),
        lambda url: url.replace("moduleId=" + MODULE, "moduleId=" + "e" * 32),
        lambda url: url.replace(
            "currentPage=6&moduleId=" + MODULE, "moduleId=" + MODULE + "&currentPage=6"
        ),
        lambda url: url.replace("currentPage", "current%50age"),
    ],
)
def test_cms_navigation_does_not_admit_alias_queries_or_reordered_parameters(change):
    with pytest.raises(ListingRejected, match="^MOUTAI_LISTING_SOURCE_INVALID$"):
        parse(6, 90, source_url=change(canonical_listing_url(6)))


ATTACH = "/eportal/attachDir/mtgf/2025/11/2025112820155182651.pdf"
FILE = "/eportal/fileDir/maotaigf/resource/cms/article/408428/527028/2022033100594955489.pdf"


def family_row(path, identity="00000000000000000000000000000001"):
    return (
        row(1, uploaded="2026-06-05 17:59:05")
        .replace("/mtgf/articleFileDir/2026-06/05/00000000000000000000000000000001.pdf", path)
        .replace("mtgf,00000000000000000000000000000001,", f"mtgf,{identity},")
    )


@pytest.mark.parametrize("path,identity", [(ATTACH, "0" * 31 + "1"), (FILE, "527028")])
def test_observed_pdf_families_keep_independent_cms_identity_and_unzoned_clock(path, identity):
    result = parse(total=1, raw=html(total=1, rows=family_row(path, identity))).rows[0]
    assert result.article_id == identity and result.document_url == ORIGIN + path
    assert result.cms_uploaded_local == "2026-06-05 17:59:05"
    assert result.published_on == date(2026, 6, 1)
    assert result.article_id != path.rsplit("/", 1)[-1][:-4]
    assert not hasattr(result, "available_at") and not hasattr(result, "implemented_at")


@pytest.mark.parametrize(
    "path",
    [
        ATTACH.replace("/2025/11/", "/2025/12/"),
        ATTACH.replace("20251128", "20251131"),
        ATTACH.replace("20251128", "20250028"),
        ATTACH.replace("20251128", "00001128"),
        ATTACH.replace("2025112820155182651", "202511282015518265"),
        ATTACH.replace("2025112820155182651", "20251128201551826511"),
        ATTACH.replace("mtgf", "other"),
        ATTACH + "?x=1",
        ATTACH + "#x",
        ATTACH.replace(".pdf", ".PDF"),
        FILE.replace("/408428/", "/408429/"),
        FILE.replace("/maotaigf/", "/mtgf/"),
        FILE.replace("/527028/", "/052702/"),
        FILE.replace("20220331", "20220230"),
        FILE.replace("2022033100594955489", "202203310059495548"),
        FILE + "?download=1",
    ],
)
def test_observed_pdf_families_reject_other_paths_bad_calendar_shape_and_filename_aliases(path):
    identity = "527028" if "/fileDir/" in path else "0" * 31 + "1"
    with pytest.raises(ListingRejected):
        parse(total=1, raw=html(total=1, rows=family_row(path, identity)))


@pytest.mark.parametrize(
    "path,identity",
    [
        (ATTACH, "527028"),
        (FILE, "527029"),
        (FILE, "0" * 31 + "1"),
        (FILE, "052702"),
        (FILE, "52702"),
        (FILE, "5270280"),
    ],
)
def test_numeric_cms_identity_is_allowed_only_in_its_exact_matching_file_directory(path, identity):
    with pytest.raises(ListingRejected):
        parse(total=1, raw=html(total=1, rows=family_row(path, identity)))


@pytest.mark.parametrize("path", [ATTACH, FILE, ORIGIN + ATTACH, ORIGIN + FILE])
def test_new_family_links_cannot_spill_outside_the_unique_direct_listing_ul(path):
    spill = f'<a href="{path}">不能隐去的其他公告</a>'
    raw = html().replace(b"</ul>", b"</ul>" + spill.encode(), 1)
    with pytest.raises(ListingRejected):
        parse(raw=raw)


def test_numeric_legacy_id_does_not_relax_original_article_file_id_binding():
    raw = html(total=1, rows=row(1)).replace(
        b"mtgf,00000000000000000000000000000001,", b"mtgf,527028,"
    )
    with pytest.raises(ListingRejected):
        parse(total=1, raw=raw)
