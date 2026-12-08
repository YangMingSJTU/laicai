"""Pure evidence boundary regressions, not live browser passes."""

import json
from copy import deepcopy
from urllib.parse import urlsplit

import pytest
from dataset_preparation_browser import (
    ORIGIN,
    admitted_read,
    bound_reference,
    bound_report_reads,
    decode,
    geometry,
    reference_headers,
    runner,
)


def test_duplicate_or_nonfinite_evidence_is_rejected():
    for value in (b'{"x":1,"x":2}', b'{"x":NaN}', b'{"x":Infinity}'):
        with pytest.raises(AssertionError):
            decode(value)


def test_unknown_original_exit_rejects_before_saved_browser_status(tmp_path):
    output = tmp_path / "browser"
    output.mkdir()
    (tmp_path / "browser-execution.json").write_text(
        json.dumps({"exit_code": None, "descendants_confirmed": True}), encoding="utf-8"
    )
    with pytest.raises(AssertionError):
        runner(output)


def test_geometry_uses_actual_client_width_and_intact_text():
    item = {
        "x": 10,
        "y": 50,
        "right": 300,
        "bottom": 94,
        "width": 290,
        "height": 44,
        "client_width": 305,
        "viewport_height": 844,
        "header_bottom": 40,
        "hit": True,
        "text_rects": [{"x": 20, "right": 290, "width": 270}],
    }
    geometry(item, (320, 844))
    for change in (
        {"height": 43},
        {"right": 306},
        {"client_width": 302},
        {"hit": False},
        {"header_bottom": 60},
        {"text_rects": [{"x": 20, "right": 310, "width": 290}]},
    ):
        with pytest.raises(AssertionError):
            geometry({**item, **change}, (320, 844))


@pytest.mark.parametrize("content_type", ["application/json", "application/json; charset=utf-8"])
def test_shared_reference_headers_do_not_require_unpromised_source_family_nosniff(content_type):
    reference_headers({"cache-control": "no-store", "content-type": content_type})


@pytest.mark.parametrize(
    "headers",
    [
        {"content-type": "application/json"},
        {"cache-control": "private", "content-type": "application/json"},
        {"cache-control": "no-store"},
        {"cache-control": "no-store", "content-type": "text/html"},
        {"cache-control": "no-store", "content-type": "application/json-unknown"},
    ],
)
def test_shared_reference_headers_still_require_json_and_no_store(headers):
    with pytest.raises((AssertionError, KeyError)):
        reference_headers(headers)


@pytest.fixture
def fixed_report():
    """Only DTO/oracle boundaries; these small values are not research facts."""
    release = {
        "id": "11111111-1111-4111-8111-111111111111",
        "draft_id": "22222222-2222-4222-8222-222222222222",
        "config": {"instrument_ids": ["XSHG:510300"]},
        "config_hash": "a" * 64,
        "code_hash": "b" * 64,
        "published_at": "2026-10-24T00:00:00+00:00",
    }
    completed = {
        "id": "33333333-3333-4333-8333-333333333333",
        "release_id": release["id"],
        "instrument_id": "XSHG:510300",
        "data_mode": "real",
        "status": "succeeded",
        "report_id": "c" * 64,
        "created_at": "2026-10-24T00:00:01+00:00",
        "updated_at": "2026-10-24T00:00:02+00:00",
        "attempt": 1,
    }
    reference = {
        "contract": "strategy-release-backtest/v1",
        "release_id": release["id"],
        "instrument_id": "XSHG:510300",
        "scope": "real",
        "config_hash": release["config_hash"],
        "code_hash": release["code_hash"],
        "checked_at": "2026-10-24T00:00:03.010000+00:00",
        "item": deepcopy(completed),
    }
    http = [
        {
            "id": 12,
            "method": "GET",
            "phase": "report",
            "url": (
                f"{ORIGIN}/api/v1/strategies/releases/{release['id']}"
                f"/backtests/{completed['id']}?scope=real&instrument_id=XSHG%3A510300"
                f"&report_id={completed['report_id']}"
            ),
            "requested_at": "2026-10-24T00:00:03.000Z",
            "received_at": "2026-10-24T00:00:03.020Z",
            "finished_at": "2026-10-24T00:00:03.040Z",
        },
        {
            "id": 13,
            "method": "GET",
            "phase": "report",
            "url": f"{ORIGIN}/api/v1/backtests/reports/{completed['report_id']}",
            "requested_at": "2026-10-24T00:00:03.021Z",
            "received_at": "2026-10-24T00:00:03.025Z",
            "finished_at": "2026-10-24T00:00:03.030Z",
        },
    ]
    return release, completed, reference, http


def test_exact_thin_get_and_report_are_admitted_only_for_original_pair(fixed_report):
    release, completed, reference, http = fixed_report
    for item in http:
        admitted_read(
            urlsplit(item["url"]),
            release,
            completed["report_id"],
            "report",
            {},
            run_id=completed["id"],
        )
    assert bound_reference(reference, release, completed).microsecond == 10000
    # Original headers precede report GET; body file saving may finish later.
    bound_report_reads(http, release, completed, reference)


@pytest.mark.parametrize(
    "change",
    [
        {"contract": "strategy-release-backtests/v1"},
        {"release_id": "44444444-4444-4444-8444-444444444444"},
        {"instrument_id": "XSHG:600519"},
        {"scope": "fixture"},
        {"config_hash": "d" * 64},
        {"code_hash": "e" * 64},
        {"checked_at": "2026-10-24T00:00:01+00:00"},
        {"unexpected": True},
    ],
)
def test_thin_response_cannot_relabel_release_or_frozen_identity(fixed_report, change):
    release, completed, reference, _http = fixed_report
    with pytest.raises(AssertionError):
        bound_reference({**reference, **change}, release, completed)


@pytest.mark.parametrize(
    "change",
    [
        {"id": "44444444-4444-4444-8444-444444444444"},
        {"report_id": "d" * 64},
        {"status": "running"},
        {"attempt": True},
        {"unexpected": True},
    ],
)
def test_entire_thin_item_must_match_actual_completed_run(fixed_report, change):
    release, completed, reference, _http = fixed_report
    reference["item"].update(change)
    with pytest.raises(AssertionError):
        bound_reference(reference, release, completed)


@pytest.mark.parametrize(
    "suffix",
    [
        "?scope=fixture&instrument_id=XSHG%3A510300&report_id=" + "c" * 64,
        "?scope=real&instrument_id=XSHG%3A600519&report_id=" + "c" * 64,
        "?scope=real&instrument_id=XSHG%3A510300&report_id=" + "d" * 64,
        "?scope=real&scope=real&instrument_id=XSHG%3A510300&report_id=" + "c" * 64,
        "?scope=real&instrument_id=XSHG%3A510300&report_id=" + "c" * 64 + "&cursor=x",
        "?scope=real&instrument_id=XSHG%3A510300",
    ],
)
def test_thin_route_query_is_closed(fixed_report, suffix):
    release, completed, _reference, http = fixed_report
    url = urlsplit(http[0]["url"].split("?", 1)[0] + suffix)
    with pytest.raises(AssertionError):
        admitted_read(url, release, completed["report_id"], "report", {}, run_id=completed["id"])


@pytest.mark.parametrize("which", ["foreign_run", "foreign_release", "early_phase"])
def test_thin_route_never_admits_another_target_or_preselection_read(fixed_report, which):
    release, completed, _reference, http = fixed_report
    url = http[0]["url"]
    if which == "foreign_run":
        url = url.replace(completed["id"], "44444444-4444-4444-8444-444444444444")
    if which == "foreign_release":
        url = url.replace(release["id"], "44444444-4444-4444-8444-444444444444")
    with pytest.raises(AssertionError):
        admitted_read(
            urlsplit(url),
            release,
            completed["report_id"],
            "create" if which == "early_phase" else "report",
            {},
            run_id=completed["id"],
        )


@pytest.mark.parametrize("change", ["missing_thin", "duplicate_thin", "early_report", "post"])
def test_report_get_requires_one_prior_actual_thin_read(fixed_report, change):
    release, completed, reference, http = fixed_report
    if change == "missing_thin":
        http.pop(0)
    elif change == "duplicate_thin":
        http.insert(1, deepcopy(http[0]))
    elif change == "early_report":
        http[1]["requested_at"] = "2026-10-24T00:00:03.019Z"
    else:
        http[0]["method"] = "POST"
    with pytest.raises(AssertionError):
        bound_report_reads(http, release, completed, reference)


@pytest.mark.parametrize(
    ("clock", "accepted"),
    [
        ("2026-10-24T00:00:02.968750+00:00", True),
        ("2026-10-24T00:00:02.968749+00:00", False),
        ("2026-10-24T00:00:03.051250+00:00", True),
        ("2026-10-24T00:00:03.051251+00:00", False),
    ],
)
def test_thin_checked_clock_uses_fixed_quantization_boundary(fixed_report, clock, accepted):
    release, completed, reference, http = fixed_report
    reference["checked_at"] = clock
    if accepted:
        bound_report_reads(http, release, completed, reference)
    else:
        with pytest.raises(AssertionError):
            bound_report_reads(http, release, completed, reference)
