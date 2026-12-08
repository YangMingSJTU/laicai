"""Explicit versioned historical fixtures, never a new source collection."""

from datetime import timedelta

from test_stock_profile_contract import NOW, parse

from laicai.market import stock_profile_contract as legacy
from laicai.market import stock_profile_current_contract as current
from laicai.market.stock_profile_read_contract import EVIDENCE_PATHS


def versioned_batch(version, *, minutes=0, changed=False):
    """Prepare valid legacy/current test history from selected-key public fixtures.

    Relabeling here creates an explicit test fixture only. Production collectors
    must parse new v2 inputs and cannot use this preparation path or refresh clocks.
    """
    module = legacy if version == 1 else current
    original = parse()
    raw = original.model_dump(mode="json")
    # Explicit synthetic historical input only: current v3 metrics were not
    # fields of v1/v2 and must never be relabelled into stored old facts.
    for key in ("eps_ttm", "eps_ttm_unit", "roe_average", "roe_average_unit"):
        raw["financials"].pop(key)
    raw["contract"], raw["parser_version"] = module.CONTRACT, module.PARSER_VERSION
    delta = timedelta(minutes=minutes)
    raw["received_at"] = NOW + delta
    for section, name in EVIDENCE_PATHS:
        evidence = raw[section][name]
        evidence["parser_version"] = module.PARSER_VERSION
        original_receipt = getattr(getattr(original, section), name).received_at
        evidence["received_at"] = original_receipt + delta
        if minutes:
            evidence["body_sha256"] = f"{minutes:064x}"
    for row in raw["distributions"]["records"]:
        row["status"] = "implemented" if version == 1 else "reported"
        if version == 1:
            row.pop("implementation_status", None)
            row.pop("payment_status", None)
        else:
            row.update(implementation_status="unverified", payment_status="unverified")
    if changed:
        raw["financials"]["net_profit"]["value"] = "46033330567.780000"
    return module.admit(raw, now=NOW + delta)
