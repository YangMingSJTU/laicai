"""Exact immutable fact validation for historical IDs, not a legacy runtime.

New collectors and writers import current_contract directly. Only readers and
ID validation dispatch old persisted payloads here without changing a byte of
their meaning, contract, receipts or source-status claims.
"""

from laicai.market import stock_profile_contract as frozen
from laicai.market import stock_profile_current_contract as previous
from laicai.market import stock_profile_v3_contract as current


def _route(value):
    try:
        raw = (
            current._plain(value)
            if isinstance(value, current.StockProfileBatch)
            else value.model_dump(mode="json", warnings=False)
            if isinstance(value, frozen.StockProfileBatch)
            else value
        )
        if type(raw) is not dict:
            raise ValueError
        contract = raw.get("contract")
        modules = {
            frozen.CONTRACT: frozen,
            previous.CONTRACT: previous,
            current.CONTRACT: current,
        }
        if type(contract) is not str or contract not in modules:
            raise ValueError
        module = modules[contract]
        return module, raw
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise frozen.StockProfileRejected() from None


def admit(value, *, now):
    module, raw = _route(value)
    return module.admit(raw, now=now)


def _digest(value, name):
    try:
        module, raw = _route(value)
        batch = module.StockProfileBatch.model_validate(raw)
        return getattr(module, name)(batch)
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        raise frozen.StockProfileRejected() from None


def evidence_digest(value):
    return _digest(value, "evidence_digest")


def semantic_digest(value):
    return _digest(value, "semantic_digest")


def receipt_id(value):
    return _digest(value, "receipt_id")
