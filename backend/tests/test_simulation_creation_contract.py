"""Public configuration is precise; request bodies cannot authorize a source."""

from decimal import Decimal

import pytest
from pydantic import ValidationError

from laicai.execution.creation_contract import CreationInput, admit_command, admit_input


def inputs(**changes):
    return {
        "scope": "fixture",
        "release_id": "1973cd42-99e7-4a2c-a296-9281e8e4084a",
        "name": "趋势实验 · 原始版本",
        "initial_cash": "999999999999.99",
        "execution_profile_id": "daily-next-open-eod/v1",
        **changes,
    }


def test_normal_request_preserves_full_capital_and_unicode():
    value = admit_input(inputs())
    assert value.initial_cash == "999999999999.99"
    assert value.name == "趋势实验 · 原始版本"
    assert admit_input(value) == value


@pytest.mark.parametrize(
    "cash",
    [
        True,
        100000,
        1.2,
        Decimal("100"),
        "0",
        "-1",
        "01",
        "1e5",
        "NaN",
        "Infinity",
        "1.0000000000001",
        "1000000000000000001",
        " 100",
        "+100",
    ],
)
def test_capital_rejects_lossy_or_out_of_kernel_values(cash):
    with pytest.raises(ValidationError):
        admit_input(inputs(initial_cash=cash))


@pytest.mark.parametrize(
    "changes",
    [
        {"name": " "},
        {"name": " name"},
        {"name": "name\n"},
        {"name": "a" * 81},
        {"release_id": "1973CD42-99E7-4A2C-A296-9281E8E4084A"},
        {"scope": "demo"},
        {"execution_profile_id": "client-rules"},
        {"test_scope": True},
        {"approved": True},
        {"rules": {}},
        {"clock": "today"},
    ],
)
def test_client_cannot_supply_identity_overrides_or_authority(changes):
    with pytest.raises(ValidationError):
        admit_input(inputs(**changes))


def test_copied_outer_model_cannot_hide_extra_authority():
    value = CreationInput.model_validate(inputs()).model_copy(update={"approved": True})
    with pytest.raises(ValidationError):
        admit_input(value)


def test_command_requires_explicit_confirmation_and_keeps_original_key():
    command = {
        **inputs(),
        "check_id": "a" * 64,
        "idempotency_key": "create:original-key",
        "confirmed": True,
    }
    value = admit_command(command)
    assert value.inputs() == admit_input(inputs())
    assert value.idempotency_key == "create:original-key"
    for bad in (False, 1, "true", None):
        with pytest.raises(ValidationError):
            admit_command({**command, "confirmed": bad})
