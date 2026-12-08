import io
from unittest.mock import Mock

import pytest

from laicai.platform import access_password as password
from laicai.platform import access_password_cli as cli

PRIVATE = "PRIVATE_PASSWORD_SENTINEL"


@pytest.mark.parametrize("value", ["", "x" * 13, "x" * 257, "\ud800", None, 42])
def test_password_byte_boundary_rejects_without_echo(value):
    with pytest.raises(ValueError) as error:
        password.password_bytes(value)
    assert str(error.value) == "ACCESS_PASSWORD_INVALID"


@pytest.mark.parametrize("value", ["x" * 14, "x" * 256, "密" * 5, "é" * 128, " e\u0301 " * 8])
def test_password_bytes_are_not_trimmed_or_unicode_normalized(value):
    assert password.password_bytes(value) == value.encode("utf-8")


def test_real_fixed_scrypt_round_trip_salt_and_tamper():
    verifier = password.hash_password(PRIVATE)
    assert password.valid_verifier(verifier)
    assert password.verify_password(PRIVATE, verifier)
    assert not password.verify_password(PRIVATE + "!", verifier)
    assert not password.verify_password("short", verifier)
    assert PRIVATE not in verifier
    assert not password.valid_verifier(verifier.upper())


def test_kdf_parameters_are_fixed_not_taken_from_verifier(monkeypatch):
    derive = Mock(return_value=b"\x01" * 64)
    monkeypatch.setattr(password.hashlib, "scrypt", derive)
    monkeypatch.setattr(password.secrets, "token_bytes", lambda count: b"\x02" * count)
    verifier = password.hash_password(PRIVATE)
    assert verifier == "scrypt$v1$" + "02" * 16 + "$" + "01" * 64
    assert derive.call_args.kwargs == {
        "salt": b"\x02" * 16,
        "n": 2**17,
        "r": 8,
        "p": 1,
        "maxmem": 256 * 1024 * 1024,
        "dklen": 64,
    }
    with pytest.raises(ValueError):
        password.verify_password(PRIVATE, "scrypt$v1$999999999$PRIVATE")
    assert derive.call_count == 1


class Tty(io.StringIO):
    def isatty(self):
        return True


def test_interactive_cli_only_outputs_deliberate_verifier(monkeypatch):
    stdout, stderr = io.StringIO(), Tty()
    monkeypatch.setattr(cli.sys, "stdin", Tty())
    monkeypatch.setattr(cli.sys, "stderr", stderr)
    monkeypatch.setattr(cli.sys, "stdout", stdout)
    monkeypatch.setattr(cli.getpass, "getpass", Mock(side_effect=[PRIVATE, PRIVATE]))
    monkeypatch.setattr(password, "hash_password", lambda _: "FIXED_VERIFIER")
    assert cli.main([]) == 0
    assert stdout.getvalue() == "FIXED_VERIFIER\n" and stderr.getvalue() == ""


@pytest.mark.parametrize(
    "kind",
    [
        "argv",
        "stdin",
        "stderr",
        "mismatch",
        "input_error",
        "kdf_error",
        "interrupt",
        "echo_fallback",
    ],
)
def test_cli_refuses_unsafe_input_and_has_only_static_failure(monkeypatch, kind):
    stdout, stderr = io.StringIO(), Tty()
    monkeypatch.setattr(cli.sys, "stdin", io.StringIO() if kind == "stdin" else Tty())
    monkeypatch.setattr(cli.sys, "stderr", io.StringIO() if kind == "stderr" else stderr)
    monkeypatch.setattr(cli.sys, "stdout", stdout)
    failure = RuntimeError(PRIVATE)
    if kind == "interrupt":
        failure = KeyboardInterrupt()
    if kind == "echo_fallback":
        failure = cli.getpass.GetPassWarning(PRIVATE)
    monkeypatch.setattr(
        cli.getpass,
        "getpass",
        Mock(
            side_effect=failure
            if kind in {"input_error", "interrupt", "echo_fallback"}
            else [PRIVATE, "OTHER" if kind == "mismatch" else PRIVATE]
        ),
    )
    monkeypatch.setattr(password, "hash_password", Mock(side_effect=RuntimeError(PRIVATE)))
    assert cli.main([PRIVATE] if kind == "argv" else []) == 1
    assert stdout.getvalue() == ""
    assert cli.sys.stderr.getvalue() == "ACCESS_PASSWORD_GENERATION_FAILED\n"
