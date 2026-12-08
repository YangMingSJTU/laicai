"""Inject one non-secret preview identity into a capability-marked current build."""

import hashlib
import os
import stat
from pathlib import Path

from laicai.platform.access_frontend import _EntryParser
from laicai.platform.restore_preview_contract import PreviewRejected, admit_descriptor

CAPABILITY = "restore-preview/v1"
MAX_DOCUMENT_BYTES = 2 * 1024 * 1024


class Entry(_EntryParser):
    def __init__(self, document, *, allow_access_gate=False):
        super().__init__(document)
        self.client = self.access_gate = 0
        self.allow_access_gate = allow_access_gate

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            values = dict(attrs)
            if len(values) != len(attrs):
                raise ValueError
            name = values.get("name", "").lower()
            if name == "laicai-restore-preview":
                raise ValueError
            if name == "laicai-restore-preview-client":
                if (
                    not self.head_open
                    or self.children
                    or self.client
                    or values.get("content") != CAPABILITY
                ):
                    raise ValueError
                self.client += 1
            if name == "laicai-access":
                if (
                    not self.allow_access_gate
                    or not self.head_open
                    or self.children
                    or self.access_gate
                    or set(values) != {"name", "content"}
                    or values.get("content") != "password"
                ):
                    raise ValueError
                self.access_gate += 1
                return  # Known void metadata; the base rejects a server gate in raw builds.
        super().handle_starttag(tag, attrs)


def _admit_document(document, *, allow_access_gate=False):
    try:
        if type(document) is not str or not 0 < len(document.encode()) <= MAX_DOCUMENT_BYTES:
            raise ValueError
        parser = Entry(document, allow_access_gate=allow_access_gate)
        parser.feed(document)
        parser.close()
        if (
            parser.head_count != 1
            or parser.head_open
            or parser.children
            or parser.client != 1
            or parser.closing is None
        ):
            raise ValueError
        return parser
    except Exception:
        raise PreviewRejected("RESTORE_PREVIEW_CONFIGURATION_INVALID") from None


def _stat_identity(value):
    # Match runtime_identity's stable source-file identity. On this Windows
    # runtime Path.stat and fstat expose different st_ctime_ns semantics.
    return value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns


def preflight_preview_frontend(index, *, require_access_capability=False):
    """Read one stable, capability-marked current index before any restore IO.

    The marker declares a trusted local build capability; it is not a signature
    or a security boundary against someone editing their own application files.
    This returns original index metadata, never a served/injected HTML hash.
    """
    try:
        if type(require_access_capability) is not bool:
            raise ValueError
        if type(index) is not type(Path()) or not index.is_absolute() or index.name != "index.html":
            raise ValueError
        if any(item.is_symlink() or item.is_junction() for item in (index, *index.parents)):
            raise ValueError
        before = index.stat()
        if (
            not stat.S_ISREG(before.st_mode)
            or before.st_nlink != 1
            or not 0 < before.st_size <= MAX_DOCUMENT_BYTES
        ):
            raise ValueError
        with index.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            raw = stream.read(MAX_DOCUMENT_BYTES + 1)
        after = index.stat()
        if (
            _stat_identity(before) != _stat_identity(opened)
            or _stat_identity(before) != _stat_identity(after)
            or len(raw) != before.st_size
        ):
            raise ValueError
        parser = _admit_document(raw.decode("utf-8", errors="strict"))
        if require_access_capability and parser.capabilities != 1:
            raise ValueError
        return {
            "contract": "restore-preview-build/v1",
            "capability": CAPABILITY,
            "source_index_bytes": len(raw),
            "source_index_sha256": hashlib.sha256(raw).hexdigest(),
        }
    except Exception:
        raise PreviewRejected("RESTORE_PREVIEW_CONFIGURATION_INVALID") from None


def freeze_preview_frontend(document, descriptor):
    descriptor = admit_descriptor(descriptor)
    parser = _admit_document(document, allow_access_gate=True)
    marker = '<meta name="laicai-restore-preview" content="' + descriptor.preview_id + '">'
    return document[: parser.closing] + marker + document[parser.closing :]
