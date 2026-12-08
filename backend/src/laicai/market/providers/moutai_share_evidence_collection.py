"""Two fixed issuer PDFs for share display; explicit calls only.

One bounded child downloads and decodes. Parent admission verifies original
bytes and reparses selected text; it is not independent PDF authentication.
"""

import base64
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import sysconfig
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    model_validator,
)

from laicai.market.providers._moutai_share_evidence_pdf import DOCUMENT_SHAPES, extract_pages
from laicai.market.providers.moutai_share_facts import (
    match_share_facts,
    parse_cancellation_confirmation,
    parse_report_shares,
)
from laicai.market.stock_share_fact_contract import (
    BOARD_URL,
    REPORT_URL,
    MatchedStockShareFacts,
)
from laicai.market.stock_share_fact_contract import (
    received_ticks as _ticks,
)

CONTRACT = "moutai-share-evidence-collection/v1"
INSTRUMENT_ID = "XSHG:600519"
WORK_SECONDS, PARENT_SECONDS, CLEANUP_SECONDS = 50, 55, 5
MAX_PDF_BYTES = 2 * 1024 * 1024
MAX_PROTOCOL_BYTES = 4 * 1024 * 1024
DOCUMENT_URLS = {"board": BOARD_URL, "interim": REPORT_URL}
KINDS = tuple(DOCUMENT_URLS)
ERROR_CODES = frozenset(
    "MOUTAI_SHARE_EVIDENCE_COLLECTION_" + suffix
    for suffix in (
        "URL_REJECTED",
        "NETWORK_UNAVAILABLE",
        "RESPONSE_REJECTED",
        "RESPONSE_TOO_LARGE",
        "PDF_REJECTED",
        "SOURCE_REJECTED",
        "CLOCK_INVALID",
        "BUNDLE_INVALID",
        "PROTOCOL_INVALID",
        "TIMEOUT",
        "FAILED",
    )
)
_QUARANTINE = None


class CollectionRejected(ValueError):
    def __init__(self, code="MOUTAI_SHARE_EVIDENCE_COLLECTION_FAILED"):
        self.code = (
            code
            if type(code) is str and code in ERROR_CODES
            else "MOUTAI_SHARE_EVIDENCE_COLLECTION_FAILED"
        )
        super().__init__(self.code)


class CollectionCleanupUnconfirmed(ConnectionError):
    def __init__(self, *, child_pid=None, child_started_at=None):
        self.code = "MOUTAI_SHARE_EVIDENCE_COLLECTION_CLEANUP_UNCONFIRMED"
        self.child_pid = child_pid if type(child_pid) is int and child_pid > 0 else None
        self.child_started_at = child_started_at
        super().__init__(self.code)


def reject(suffix):
    raise CollectionRejected("MOUTAI_SHARE_EVIDENCE_COLLECTION_" + suffix) from None


def _received(value):
    _ticks(value)
    return value


def _array(value):
    if type(value) not in (list, tuple):
        raise ValueError
    return tuple(value)


class FrozenModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        revalidate_instances="always",
        validate_default=True,
    )

    @model_validator(mode="wrap")
    @classmethod
    def original_fields(cls, value, handler):
        if isinstance(value, BaseModel):
            if type(value) is not cls:
                raise ValueError
            fields, extra = dict(value.__dict__), value.__pydantic_extra__
            if set(fields) != set(cls.model_fields) or value.__pydantic_private__ is not None:
                raise ValueError
            if extra is not None and type(extra) is not dict:
                raise ValueError
            extra = extra or {}
            if fields.keys() & extra.keys():
                raise ValueError
            value = fields | extra
        return handler(value)


Received = Annotated[StrictStr, BeforeValidator(_received)]
Kind = Literal["board", "interim"]


class Page(FrozenModel):
    number: Annotated[StrictInt, Field(ge=1, le=110)]
    text: Annotated[StrictStr, Field(min_length=1, max_length=20_000)]

    @model_validator(mode="after")
    def checked(self):
        if any(
            (ord(char) < 32 and char not in "\r\n\t\f") or 127 <= ord(char) <= 159
            for char in self.text
        ):
            raise ValueError
        return self


class Document(FrozenModel):
    kind: Kind
    document_url: Annotated[StrictStr, Field(min_length=1, max_length=2048)]
    document_sha256: Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]
    document_size: Annotated[StrictInt, Field(ge=1, le=MAX_PDF_BYTES)]
    received_at: Received
    raw_pdf_base64: Annotated[StrictStr, Field(min_length=8, max_length=2_796_204)]
    pages: Annotated[tuple[Page, ...], BeforeValidator(_array), Field(min_length=5, max_length=5)]

    @model_validator(mode="after")
    def checked(self):
        _, selected, maximum = DOCUMENT_SHAPES[self.kind]
        if (
            self.document_url != DOCUMENT_URLS[self.kind]
            or tuple(page.number for page in self.pages) != selected
        ):
            raise ValueError
        raw = base64.b64decode(self.raw_pdf_base64, validate=True)
        if (
            not raw.startswith(b"%PDF-")
            or not 0 < len(raw) == self.document_size <= maximum
            or base64.b64encode(raw).decode("ascii") != self.raw_pdf_base64
            or hashlib.sha256(raw).hexdigest() != self.document_sha256
        ):
            raise ValueError
        return self


def _sources(bundle) -> MatchedStockShareFacts:
    values = {}
    for document in bundle.documents:
        metadata = dict(
            url=document.document_url,
            document_sha256=document.document_sha256,
            document_size=document.document_size,
            received_at=document.received_at,
        )
        pages = {page.number: page.text for page in document.pages}
        parser = (
            parse_cancellation_confirmation if document.kind == "board" else parse_report_shares
        )
        values[document.kind] = parser(pages, **metadata)
    return match_share_facts(values["board"], values["interim"])


class CollectionBundle(FrozenModel):
    contract: Literal["moutai-share-evidence-collection/v1"] = CONTRACT
    instrument_id: Literal["XSHG:600519"] = INSTRUMENT_ID
    started_at: Received
    completed_at: Received
    documents: Annotated[
        tuple[Document, ...], BeforeValidator(_array), Field(min_length=2, max_length=2)
    ]

    @model_validator(mode="after")
    def checked(self):
        if tuple(document.kind for document in self.documents) != KINDS:
            raise ValueError
        clocks = [
            self.started_at,
            *(document.received_at for document in self.documents),
            self.completed_at,
        ]
        if any(
            _ticks(left) > _ticks(right) for left, right in zip(clocks, clocks[1:], strict=False)
        ):
            raise ValueError
        if sum(document.document_size for document in self.documents) > MAX_PDF_BYTES:
            raise ValueError
        if _ticks(self.completed_at) - _ticks(self.started_at) > WORK_SECONDS * 10_000_000:
            raise ValueError
        _sources(self)
        return self


def validate_bundle(value):
    try:
        result = CollectionBundle.model_validate(value)
        if len(result.model_dump_json().encode("utf-8")) > MAX_PROTOCOL_BYTES:
            raise ValueError
        return result
    except CollectionRejected:
        raise
    except Exception:
        reject("BUNDLE_INVALID")


def parse_sources(value):
    return _sources(validate_bundle(value))


def utc_now():
    return datetime.now(UTC)


def _sample(clock):
    value = clock()
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() != timedelta(0):
        reject("CLOCK_INVALID")
    result = value.isoformat()
    try:
        _ticks(result)
    except Exception:
        reject("CLOCK_INVALID")
    return result


def _remaining(deadline):
    if type(deadline) not in (int, float) or not math.isfinite(deadline):
        reject("TIMEOUT")
    value = deadline - time.monotonic()
    if value <= 0:
        reject("TIMEOUT")
    return min(10, value)


def _request_url(url):
    if type(url) is not str or url not in DOCUMENT_URLS.values():
        reject("URL_REJECTED")
    return next(kind for kind, expected in DOCUMENT_URLS.items() if expected == url)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            fp.close()
        finally:
            reject("RESPONSE_REJECTED")


def download(url, *, deadline):
    if _QUARANTINE is not None:
        raise _QUARANTINE[2]
    kind = _request_url(url)
    maximum = DOCUMENT_SHAPES[kind][2]
    request = Request(
        url,
        headers={
            "Accept": "application/pdf",
            "Accept-Encoding": "identity",
            "User-Agent": "laicai-local-research/0.1",
            "Referer": "https://www.moutaichina.com/mtgf/tzzgx/gsgg/index.html",
        },
    )
    try:
        with build_opener(ProxyHandler({}), _NoRedirect()).open(
            request, timeout=_remaining(deadline)
        ) as response:
            get_all = getattr(response.headers, "get_all", None)
            if get_all is not None:
                for name in ("Content-Type", "Content-Encoding", "Content-Length"):
                    values = get_all(name)
                    if values is not None and len(values) != 1:
                        reject("RESPONSE_REJECTED")
            content_type = response.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
            length = response.headers.get("Content-Length")
            if (
                type(response.status) is not int
                or response.status != 200
                or response.geturl() != url
                or content_type not in {"application/pdf", "application/octet-stream"}
                or response.headers.get("Content-Encoding", "").strip().lower()
                not in {"", "identity"}
            ):
                reject("RESPONSE_REJECTED")
            if length is not None:
                if type(length) is not str or re.fullmatch(r"0|[1-9][0-9]{0,8}", length) is None:
                    reject("RESPONSE_REJECTED")
                if int(length) > maximum:
                    reject("RESPONSE_TOO_LARGE")
            chunks, size = [], 0
            while True:
                _remaining(deadline)
                chunk = response.read(65_536)
                if type(chunk) is not bytes:
                    reject("RESPONSE_REJECTED")
                if not chunk:
                    break
                size += len(chunk)
                if size > maximum:
                    reject("RESPONSE_TOO_LARGE")
                chunks.append(chunk)
            _remaining(deadline)
            raw = b"".join(chunks)
            if not raw.startswith(b"%PDF-") or (length is not None and len(raw) != int(length)):
                reject("RESPONSE_REJECTED")
            return raw
    except HTTPError as error:
        try:
            error.close()
        finally:
            reject("RESPONSE_REJECTED")
    except (URLError, OSError, TimeoutError):
        reject("NETWORK_UNAVAILABLE")
    except CollectionRejected:
        raise
    except Exception:
        reject("RESPONSE_REJECTED")


def collect(*, clock=utc_now, fetch=download, extractor=extract_pages, deadline=None):
    if _QUARANTINE is not None:
        raise _QUARANTINE[2]
    try:
        current = time.monotonic()
        if deadline is None:
            deadline = current + WORK_SECONDS
        if (
            type(deadline) not in (int, float)
            or not math.isfinite(deadline)
            or deadline > current + WORK_SECONDS
        ):
            reject("TIMEOUT")
        _remaining(deadline)
        started = _sample(clock)
        documents, total = [], 0
        previous = started
        for kind, url in DOCUMENT_URLS.items():
            _remaining(deadline)
            raw = fetch(url, deadline=deadline)
            stamp = _sample(clock)
            if _ticks(stamp) < _ticks(previous):
                reject("CLOCK_INVALID")
            previous = stamp
            _remaining(deadline)
            if type(raw) is not bytes or not 0 < len(raw) <= DOCUMENT_SHAPES[kind][2]:
                reject("RESPONSE_TOO_LARGE")
            total += len(raw)
            if total > MAX_PDF_BYTES:
                reject("RESPONSE_TOO_LARGE")
            try:
                pages = extractor(raw, kind=kind)
            except Exception:
                reject("PDF_REJECTED")
            if (
                type(pages) is not dict
                or any(type(number) is not int for number in pages)
                or set(pages) != set(DOCUMENT_SHAPES[kind][1])
            ):
                reject("PDF_REJECTED")
            documents.append(
                Document(
                    kind=kind,
                    document_url=url,
                    document_sha256=hashlib.sha256(raw).hexdigest(),
                    document_size=len(raw),
                    received_at=stamp,
                    raw_pdf_base64=base64.b64encode(raw).decode("ascii"),
                    pages=tuple(
                        Page(number=number, text=pages[number])
                        for number in DOCUMENT_SHAPES[kind][1]
                    ),
                )
            )
            _remaining(deadline)
        completed = _sample(clock)
        result = validate_bundle(
            dict(
                contract=CONTRACT,
                instrument_id=INSTRUMENT_ID,
                started_at=started,
                completed_at=completed,
                documents=tuple(documents),
            )
        )
        _remaining(deadline)
        return result
    except (CollectionRejected, CollectionCleanupUnconfirmed):
        raise
    except Exception:
        reject("SOURCE_REJECTED")


def _pairs(items):
    value = {}
    for key, child in items:
        if key in value:
            raise ValueError
        value[key] = child
    return value


def _no_number(_):
    raise ValueError


def _parent_budget(deadline, *, reserve=0):
    if type(deadline) not in (int, float) or not math.isfinite(deadline):
        reject("TIMEOUT")
    remaining = deadline - time.monotonic() - reserve
    if remaining <= 0:
        reject("TIMEOUT")
    return remaining


def _reap(process, *, deadline, started_at):
    global _QUARANTINE
    try:
        if type(process.poll()) is int:
            return
        remaining = min(CLEANUP_SECONDS, deadline - time.monotonic())
        if remaining > 0 and type(process.wait(timeout=remaining)) is int:
            return
    except BaseException:
        pass
    error = CollectionCleanupUnconfirmed(child_pid=process.pid, child_started_at=started_at)
    _QUARANTINE = (process, started_at, error)
    raise error from None


def _runtime_paths():
    prefix = Path(sys.prefix).resolve()
    executable = Path(sys.executable).absolute()
    packages = Path(sysconfig.get_path("purelib")).resolve()
    if (
        prefix == Path(sys.base_prefix).resolve()
        or not (prefix / "pyvenv.cfg").is_file()
        or not executable.is_file()
        or executable.parent.parent.resolve() != prefix
        or not packages.is_dir()
        or not packages.is_relative_to(prefix)
    ):
        reject("PROTOCOL_INVALID")
    return executable, prefix, packages


def _run_child(*, deadline, started_at):
    if _QUARANTINE is not None:
        raise _QUARANTINE[2]
    env = {
        key: value
        for key, value in os.environ.items()
        if key.lower() in {"systemroot", "windir", "temp", "tmp", "lang", "lc_all"}
    }
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        with tempfile.TemporaryFile(mode="w+b") as output:
            executable, prefix, packages = _runtime_paths()
            command = [
                str(executable),
                "-I",
                "-S",
                "-X",
                "utf8",
                str(Path(__file__).with_name("_moutai_share_evidence_bootstrap.py")),
                str(prefix),
                str(packages),
                str(deadline - CLEANUP_SECONDS),
            ]
            process = None
            try:
                _parent_budget(deadline, reserve=CLEANUP_SECONDS)
                process = subprocess.Popen(
                    command,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=subprocess.DEVNULL,
                    env=env,
                    close_fds=True,
                    shell=False,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                process.wait(timeout=_parent_budget(deadline, reserve=CLEANUP_SECONDS))
            except subprocess.TimeoutExpired:
                reject("TIMEOUT")
            finally:
                if process is not None:
                    _reap(process, deadline=deadline, started_at=started_at)
            _parent_budget(deadline)
            if process.returncode == 124:
                reject("TIMEOUT")
            if not 0 < os.fstat(output.fileno()).st_size <= MAX_PROTOCOL_BYTES:
                reject("PROTOCOL_INVALID")
            output.seek(0)
            raw = output.read(MAX_PROTOCOL_BYTES + 1)
            if not 0 < len(raw) <= MAX_PROTOCOL_BYTES:
                reject("PROTOCOL_INVALID")
            _parent_budget(deadline)
            return raw, process.returncode
    except BaseException as error:
        if _QUARANTINE is not None:
            raise _QUARANTINE[2] from None
        if isinstance(error, CollectionRejected) or not isinstance(error, Exception):
            raise
        reject("PROTOCOL_INVALID")


def collect_bounded():
    if _QUARANTINE is not None:
        raise _QUARANTINE[2]
    try:
        started = _sample(utc_now)
        deadline = time.monotonic() + PARENT_SECONDS
        raw, returncode = _run_child(deadline=deadline, started_at=started)
        completed = _sample(utc_now)
        _parent_budget(deadline)
        if type(returncode) is int and returncode == 124:
            reject("TIMEOUT")
        if (
            type(raw) is not bytes
            or not 0 < len(raw) <= MAX_PROTOCOL_BYTES
            or type(returncode) is not int
        ):
            raise ValueError
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_pairs,
            parse_constant=_no_number,
            parse_float=_no_number,
        )
        if returncode != 0:
            if (
                type(value) is dict
                and set(value) == {"error"}
                and type(value["error"]) is str
                and value["error"] in ERROR_CODES
            ):
                raise CollectionRejected(value["error"])
            raise ValueError
        bundle = validate_bundle(value)
        if (
            not _ticks(started)
            <= _ticks(bundle.started_at)
            <= _ticks(bundle.completed_at)
            <= _ticks(completed)
        ):
            reject("CLOCK_INVALID")
        _parent_budget(deadline)
        return bundle
    except (CollectionCleanupUnconfirmed, CollectionRejected):
        raise
    except Exception:
        reject("PROTOCOL_INVALID")
