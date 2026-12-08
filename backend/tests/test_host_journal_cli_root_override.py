"""Explicit scheduled configuration cannot adopt an unrelated caller root."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from laicai.platform import host_journal as journal


def forbidden(*_args, **_kwargs):
    raise AssertionError("Disabled recording must not inspect configuration or facts")


def test_explicit_off_skips_environment_context_placement_and_files(monkeypatch):
    for name in ("JournalOptions", "configured_forbidden", "begin", "cli_context"):
        monkeypatch.setattr(journal, name, forbidden)
    monkeypatch.setattr(journal.files, "open_root", forbidden)
    result = journal.begin_cli("backup.schedule.run", root_path=None)
    assert result.status == "disabled" and result.occurrence_id is None


def test_explicit_root_uses_original_object_and_never_reads_environment(monkeypatch):
    path, plan = Path("D:/owned-journal"), Path("D:/owned-plan")
    expected = journal.Attempt("a" * 32, "started")
    calls = []
    monkeypatch.setattr(journal, "JournalOptions", forbidden)
    monkeypatch.setattr(journal, "configured_forbidden", lambda *, extra: ("known", *extra))

    def begin(action, **kwargs):
        calls.append((action, kwargs))
        return expected

    monkeypatch.setattr(journal, "begin", begin)
    assert (
        journal.begin_cli("backup.schedule.run", root_path=path, forbidden_roots=(plan,))
        is expected
    )
    assert calls == [
        (
            "backup.schedule.run",
            {
                "root_path": path,
                "actor": {"kind": "local_program", "channel": "cli"},
                "context": journal.cli_context,
                "forbidden_roots": ("known", plan),
            },
        )
    ]
    assert calls[0][1]["root_path"] is path


def test_omitted_override_preserves_existing_cli_environment_configuration(monkeypatch):
    path = Path("D:/environment-journal")
    expected = journal.Attempt("b" * 32, "started")
    monkeypatch.setattr(journal, "JournalOptions", lambda: SimpleNamespace(root=path))
    monkeypatch.setattr(journal, "configured_forbidden", lambda *, extra: tuple(extra))
    calls = []

    def begin(action, **kwargs):
        calls.append(kwargs["root_path"])
        return expected

    monkeypatch.setattr(journal, "begin", begin)
    assert journal.begin_cli("backup.create") is expected
    assert calls == [path]


@pytest.mark.parametrize("path", [Path("relative-journal"), "D:/string-not-a-Path"])
def test_invalid_explicit_root_stays_unconfirmed_without_source_io(monkeypatch, path):
    monkeypatch.setattr(journal, "JournalOptions", forbidden)
    monkeypatch.setattr(journal, "configured_forbidden", lambda *, extra: ())
    monkeypatch.setattr(journal.files, "open_root", forbidden)
    monkeypatch.setattr(journal, "cli_context", forbidden)
    result = journal.begin_cli("backup.schedule.run", root_path=path)
    assert result.status == "unconfirmed" and len(result.occurrence_id) == 32


def test_explicit_recording_error_is_auxiliary_but_interruption_keeps_its_meaning(monkeypatch):
    path = Path("D:/owned-journal")
    monkeypatch.setattr(journal, "JournalOptions", forbidden)
    monkeypatch.setattr(journal, "configured_forbidden", lambda *, extra: ())

    def failed(*_args, **_kwargs):
        raise RuntimeError("private diagnostic must not escape")

    monkeypatch.setattr(journal, "begin", failed)
    result = journal.begin_cli("backup.schedule.run", root_path=path)
    assert result.status == "unconfirmed" and len(result.occurrence_id) == 32

    def interrupted(*_args, **_kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(journal, "begin", interrupted)
    with pytest.raises(KeyboardInterrupt):
        journal.begin_cli("backup.schedule.run", root_path=path)
