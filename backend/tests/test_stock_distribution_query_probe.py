"""CLI syntax and failures never start collection or leak source exceptions."""

import json
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from laicai.market import stock_distribution_query_probe as probe


@pytest.mark.parametrize("args", [[], ["--once", "--force"], ["--url", "PRIVATE_SENTINEL"]])
def test_unknown_arguments_are_rejected_before_collection(args, capsys, monkeypatch):
    from laicai.market.providers import stock_distribution_query_transport as transport

    monkeypatch.setattr(transport, "collect_bounded", lambda: pytest.fail("source IO"))
    assert probe.main(args) == 2
    output = json.loads(capsys.readouterr().out)
    assert output == {
        "status": "rejected",
        "reason_code": "STOCK_DISTRIBUTION_QUERY_COMMAND_REQUIRED",
    }


def test_help_is_read_only(capsys, monkeypatch):
    from laicai.market.providers import stock_distribution_query_transport as transport

    monkeypatch.setattr(transport, "collect_bounded", lambda: pytest.fail("source IO"))
    assert probe.main(["--help"]) == 0
    assert "no database, Worker or publication" in capsys.readouterr().out


@pytest.mark.parametrize(
    "error", [RuntimeError("PRIVATE_SENTINEL"), SystemExit("PRIVATE_SENTINEL")]
)
def test_collection_failures_are_static(error, capsys, monkeypatch):
    from laicai.market.providers import stock_distribution_query_transport as transport

    def failed():
        raise error

    monkeypatch.setattr(transport, "collect_bounded", failed)
    assert probe.main(["--once"]) == 1
    output = capsys.readouterr()
    assert "PRIVATE_SENTINEL" not in output.out + output.err
    assert json.loads(output.out) == {
        "status": "failed",
        "reason_code": "STOCK_DISTRIBUTION_QUERY_PROBE_UNAVAILABLE",
    }


def test_summary_never_claims_publication_or_economic_coverage(capsys, monkeypatch):
    from laicai.market import stock_distribution_query_contract as contract
    from laicai.market.providers import stock_distribution_query_transport as transport

    batch = SimpleNamespace(
        contract="sse-stock-distribution-query/v1",
        instrument_id="XSHG:600519",
        completed_at=datetime(2026, 10, 20, 12, tzinfo=UTC),
        records=(SimpleNamespace(ex_date=date(2026, 6, 26)),),
        semantic_digest="1" * 64,
        receipt_digest="2" * 64,
    )
    monkeypatch.setattr(transport, "collect_bounded", lambda: batch)
    monkeypatch.setattr(contract, "admit", lambda value, **_: value)
    assert probe.main(["--once"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["published"] is False
    assert output["listing_complete_for_query"] is True
    assert output["record_count"] == 1
    assert output["observed_earliest_ex_date"] == "2026-06-26"
    assert output["economic_history_complete"] == output["ttm_coverage"] == "unverified"
    assert output["server_snapshot_atomicity"] == "unverified"
    assert output["ttm_cash_per_share"] is output["ttm_yield"] is None


@pytest.mark.parametrize("pid", [12345, None, True, -1, 2**32, "PRIVATE_SENTINEL"])
def test_unconfirmed_cleanup_is_actionable_not_hidden_as_normal_failure(pid, capsys, monkeypatch):
    from laicai.market.providers import stock_distribution_query_transport as transport

    error = transport.StockDistributionQueryTransportError(
        "STOCK_DISTRIBUTION_QUERY_CLEANUP_UNCONFIRMED", child_pid=pid
    )
    # The CLI also validates this attribute independently of the constructor.
    error.child_pid = pid

    def failed():
        raise error

    monkeypatch.setattr(transport, "collect_bounded", failed)
    assert probe.main(["--once"]) == 3
    captured = capsys.readouterr()
    assert "PRIVATE_SENTINEL" not in captured.out + captured.err
    output = json.loads(captured.out)
    assert output["status"] == "cleanup_unconfirmed"
    assert output["reason_code"] == "STOCK_DISTRIBUTION_QUERY_CLEANUP_UNCONFIRMED"
    assert output["child_exit_confirmed"] is False and output["published"] is False
    assert output.get("child_pid") == (pid if type(pid) is int and 0 < pid < 2**32 else None)


def test_other_transport_errors_do_not_disclose_internal_pid(capsys, monkeypatch):
    from laicai.market.providers import stock_distribution_query_transport as transport

    def failed():
        raise transport.StockDistributionQueryTransportError(
            "STOCK_DISTRIBUTION_QUERY_SOURCE_UNAVAILABLE", child_pid=12345
        )

    monkeypatch.setattr(transport, "collect_bounded", failed)
    assert probe.main(["--once"]) == 1
    output = json.loads(capsys.readouterr().out)
    assert output["status"] == "failed"
    assert "child_pid" not in output
