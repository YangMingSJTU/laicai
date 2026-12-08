"""Offline regression for subprocess fixture diagnostics; no processes or database."""

import traceback
from pprint import pformat

import pytest
from _pytest._io.saferepr import safeformat, saferepr
from process_database_support import RedactedEnvironment


def environment():
    return RedactedEnvironment({"API_TOKEN": "synthetic-environment-secret", "ORDINARY": "value"})


@pytest.mark.parametrize("render", [repr, str, pformat, saferepr, safeformat])
def test_environment_diagnostics_do_not_expose_values(render):
    value = environment()
    for diagnostic in (render(value), render([value]), render({"process_env": value.copy()})):
        assert "synthetic-environment-secret" not in diagnostic
        assert "API_TOKEN" not in diagnostic
        assert "subprocess environment redacted" in diagnostic


def test_environment_mapping_and_copy_preserve_subprocess_values():
    value = environment()
    copied = value.copy()
    assert type(copied) is RedactedEnvironment
    assert dict(copied) == dict(value)
    assert copied["API_TOKEN"] == "synthetic-environment-secret"
    copied["ORDINARY"] = "changed"
    copied.pop("API_TOKEN")
    assert value["ORDINARY"] == "value"
    assert "API_TOKEN" in value
    assert list(value) == ["API_TOKEN", "ORDINARY"]


def fail_with_environment(process_env):
    assert process_env
    raise RuntimeError("synthetic failure")


def test_environment_locals_are_redacted_in_python_and_pytest_tracebacks():
    with pytest.raises(RuntimeError) as caught:
        fail_with_environment(environment())
    python_report = "".join(
        traceback.TracebackException.from_exception(caught.value, capture_locals=True).format()
    )
    pytest_report = str(caught.getrepr(showlocals=True, style="long"))
    for report in (python_report, pytest_report):
        assert "synthetic-environment-secret" not in report
        assert "subprocess environment redacted" in report
