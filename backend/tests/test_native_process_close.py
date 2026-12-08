"""Real NativeProcess methods, fake Win32 calls only; no native handles or processes."""

import ctypes
from ctypes import wintypes
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from laicai.platform import local_control as control


def process(close_result=1):
    native = control.NativeProcess.__new__(control.NativeProcess)
    call = (
        Mock(side_effect=close_result)
        if isinstance(close_result, BaseException)
        else Mock(return_value=close_result)
    )
    native.kernel = SimpleNamespace(
        CloseHandle=call, GetExitCodeProcess=Mock(), WaitForSingleObject=Mock()
    )
    native.w = wintypes
    native.handle = 42
    native.close_attempted = native.cleanup_confirmed = False
    return native


def test_successful_close_confirms_bool_and_is_idempotent():
    native = process(2)
    native.close()
    assert native.handle is None
    assert native.close_attempted is True and native.cleanup_confirmed is True
    native.close()
    native.kernel.CloseHandle.assert_called_once_with(42)


@pytest.mark.parametrize("result", [0, RuntimeError("driver"), KeyboardInterrupt(), SystemExit(7)])
def test_unknown_close_retains_handle_and_never_retries(result):
    native = process(result)
    expected = type(result) if isinstance(result, BaseException) else control.ControlError
    with pytest.raises(expected) as raised:
        native.close()
    if isinstance(result, BaseException):
        assert raised.value is result
    assert native.handle == 42 and native.close_attempted is True
    assert native.cleanup_confirmed is False
    with pytest.raises(control.ControlError):
        native.close()
    native.kernel.CloseHandle.assert_called_once_with(42)


@pytest.mark.parametrize("state", ["closed", "unknown"])
@pytest.mark.parametrize("operation", ["exit_code", "wait", "__enter__"])
def test_closed_or_unknown_handle_cannot_be_used(state, operation):
    native = process(0 if state == "unknown" else 1)
    if state == "unknown":
        with pytest.raises(control.ControlError):
            native.close()
    else:
        native.close()
    with pytest.raises(control.ControlError):
        getattr(native, operation)(1234) if operation == "wait" else getattr(native, operation)()
    native.kernel.GetExitCodeProcess.assert_not_called()
    native.kernel.WaitForSingleObject.assert_not_called()


@pytest.mark.parametrize("primary", [RuntimeError("body"), KeyboardInterrupt(), SystemExit(8)])
@pytest.mark.parametrize(
    "secondary", [0, RuntimeError("close"), KeyboardInterrupt(), SystemExit(9)]
)
def test_context_cleanup_never_replaces_body_primary(primary, secondary):
    native = process(secondary)
    with pytest.raises(BaseException) as raised:
        with native:
            raise primary
    assert raised.value is primary
    assert native.handle == 42 and native.cleanup_confirmed is False
    assert primary.cleanup_confirmed is False
    assert native in primary._native_cleanup_retained
    native.kernel.CloseHandle.assert_called_once_with(42)


@pytest.mark.parametrize("inner_error", [0, KeyboardInterrupt(), SystemExit(9)])
def test_nested_contexts_attempt_both_closes_and_keep_first_failure(inner_error):
    outer, inner = process(0), process(inner_error)
    expected = type(inner_error) if isinstance(inner_error, BaseException) else control.ControlError
    with pytest.raises(expected) as raised:
        with outer, inner:
            pass
    if isinstance(inner_error, BaseException):
        assert raised.value is inner_error
    assert all(native.cleanup_confirmed is False for native in (outer, inner))
    assert all(native.kernel.CloseHandle.call_count == 1 for native in (outer, inner))
    assert all(native in raised.value._native_cleanup_retained for native in (outer, inner))


@pytest.mark.parametrize("primary", [RuntimeError("identity"), KeyboardInterrupt(), SystemExit(5)])
@pytest.mark.parametrize(
    "secondary", [0, RuntimeError("close"), KeyboardInterrupt(), SystemExit(6)]
)
def test_partial_constructor_preserves_first_exception_and_unknown_handle(
    monkeypatch, primary, secondary
):
    native = process(secondary)
    kernel = native.kernel
    kernel.OpenProcess = Mock(return_value=42)
    kernel.GetProcessTimes = Mock(side_effect=primary)
    kernel.QueryFullProcessImageNameW = Mock()
    monkeypatch.setattr(control, "_windows", lambda: (wintypes, kernel, None))
    with pytest.raises(BaseException) as raised:
        native.__init__(123)
    assert raised.value is primary
    assert native.handle == 42 and native.cleanup_confirmed is False
    assert native.close_attempted is True
    assert primary.cleanup_confirmed is False and native in primary._native_cleanup_retained
    assert kernel.CloseHandle.restype is wintypes.BOOL
    kernel.CloseHandle.assert_called_once_with(42)


def test_partial_constructor_clean_close_preserves_primary_and_confirms(monkeypatch):
    primary = KeyboardInterrupt()
    native = process(1)
    kernel = native.kernel
    kernel.OpenProcess = Mock(return_value=42)
    kernel.GetProcessTimes = Mock(side_effect=primary)
    kernel.QueryFullProcessImageNameW = Mock()
    monkeypatch.setattr(control, "_windows", lambda: (wintypes, kernel, None))
    with pytest.raises(KeyboardInterrupt) as raised:
        native.__init__(123)
    assert raised.value is primary
    assert native.handle is None and native.cleanup_confirmed is True
    assert native.close_attempted is True
    assert kernel.CloseHandle.restype is wintypes.BOOL


def test_constructor_open_failure_does_not_attempt_to_close(monkeypatch):
    native = process(1)
    kernel = native.kernel
    kernel.OpenProcess = Mock(return_value=None)
    kernel.GetProcessTimes = Mock()
    kernel.QueryFullProcessImageNameW = Mock()
    monkeypatch.setattr(control, "_windows", lambda: (wintypes, kernel, None))
    with pytest.raises(control.ControlError):
        native.__init__(123)
    assert native.handle is None and native.cleanup_confirmed is True
    assert native.close_attempted is False
    kernel.CloseHandle.assert_not_called()


def test_live_methods_keep_original_win32_calls():
    native = process()

    def code(_handle, pointer):
        ctypes.cast(pointer, ctypes.POINTER(wintypes.DWORD)).contents.value = 259
        return 1

    native.kernel.GetExitCodeProcess.side_effect = code
    native.kernel.WaitForSingleObject.return_value = 0
    with native as same:
        assert same is native
        assert native.exit_code() == native.wait(1234) == 259
    assert native.cleanup_confirmed is True
