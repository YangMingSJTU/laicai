"""Offline browser-proof digest boundaries; no PG, HTTP or browser resources."""

from copy import deepcopy

import pytest
import release_report_link_live_pg as subject

from laicai.research.backtests.service import digest as backtest_digest
from laicai.research.strategies.service import digest as release_digest


@pytest.mark.parametrize("name", ["Exact release", "双均线趋势", "报告 🔎 与依据", "é / e\u0301"])
def test_browser_verifier_uses_original_release_digest_including_unicode(name):
    config = {"name": name, "parameters": {"fast_period": 1, "slow_period": 2}}
    subject._link_release_config({"config": config, "config_hash": release_digest(config)})


def test_release_config_object_key_order_is_not_a_different_original_digest():
    original = {"name": "双均线趋势", "parameters": {"fast_period": 1, "slow_period": 2}}
    reordered = {"parameters": {"slow_period": 2, "fast_period": 1}, "name": "双均线趋势"}
    subject._link_release_config({"config": reordered, "config_hash": release_digest(original)})


@pytest.mark.parametrize(
    "kind", ["unicode-utf8-digest", "changed-name", "changed-parameter", "hash-label"]
)
def test_report_or_changed_config_digest_cannot_replace_the_original_release(kind):
    config = {"name": "双均线趋势", "parameters": {"fast_period": 1, "slow_period": 2}}
    value = {"config": deepcopy(config), "config_hash": release_digest(config)}
    if kind == "unicode-utf8-digest":
        value["config_hash"] = backtest_digest(config)
        assert value["config_hash"] != release_digest(config)
    elif kind == "changed-name":
        value["config"]["name"] = "另一版本"
    elif kind == "changed-parameter":
        value["config"]["parameters"]["fast_period"] = 2
    else:
        value["config_hash"] = "f" * 64
    with pytest.raises(AssertionError):
        subject._link_release_config(value)
