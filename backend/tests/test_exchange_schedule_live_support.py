"""Pure unknown-outcome retention checks for the finite live acceptance helper."""

from types import SimpleNamespace

import pytest
import test_exchange_schedule_live_pg as live


@pytest.mark.parametrize("phase", ["write", "transaction_exit", "session_exit"])
def test_any_write_commit_or_session_failure_is_unconfirmed_before_lease_cleanup(
    monkeypatch, phase
):
    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            if phase == "session_exit":
                raise OSError("PRIVATE_DRIVER_DIAGNOSTIC")

        def begin(self):
            class Transaction:
                def __enter__(self):
                    return self

                def __exit__(self, *_):
                    if phase == "transaction_exit":
                        raise OSError("PRIVATE_COMMIT_DIAGNOSTIC")

            return Transaction()

    def store(*_):
        if phase == "write":
            raise OSError("PRIVATE_STATEMENT_DIAGNOSTIC")
        return "a" * 64

    monkeypatch.setattr(live, "Session", lambda _: Session())
    monkeypatch.setattr(live.storage, "store_schedule_reference", store)
    with pytest.raises(live.LiveOutcomeUnconfirmed) as error:
        live._store_once(object(), {})
    assert error.value.code == str(error.value) == live.UNKNOWN
    assert "PRIVATE" not in str(error.value)


@pytest.mark.parametrize("kind", [KeyboardInterrupt, SystemExit])
@pytest.mark.parametrize("secondary_cleanup_failure", [False, True])
def test_original_interruption_instance_keeps_retention_code(
    monkeypatch, kind, secondary_cleanup_failure
):
    original = kind()

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            if secondary_cleanup_failure:
                raise OSError("PRIVATE_SECONDARY_CLEANUP")
            return False

        def begin(self):
            return self

    def interrupt(*_):
        raise original

    monkeypatch.setattr(live, "Session", lambda _: Session())
    monkeypatch.setattr(live, "storage", SimpleNamespace(store_schedule_reference=interrupt))
    with pytest.raises(kind) as error:
        live._store_once(object(), {})
    assert error.value is original and original.code == live.UNKNOWN
