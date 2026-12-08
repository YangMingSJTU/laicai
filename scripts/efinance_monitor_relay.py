"""Owned, loopback-only efinance relay. Import is inert; no timer or quote cache.

The SDK selects the request. Prices and clocks are admitted from its original
JSON entity bytes, never from a Pandas float or a newly generated clock.
"""

import argparse
import contextlib
import ctypes
import hashlib
import http.server
import importlib.util
import json
import os
import re
import socket
import ssl
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from pathlib import Path
from uuid import uuid4

CAP = 128 * 1024
UPSTREAM = "https://push2.eastmoney.com/api/qt/ulist.np/get"
TENCENT_UPSTREAM = "https://qt.gtimg.cn/q=sh600519,sh510300"
SYMBOLS = ["1.600519", "1.510300"]
IDENTITIES = {"1.600519": "STOCK:SH.600519", "1.510300": "ETF:SH.510300"}
EXPANDED_CONFIG = "monitor-local-quote-relay-config/v3"
DYNAMIC_CONFIG = "monitor-local-quote-relay-config/v4"
SOURCE_ID = "efinance-eastmoney-local-v1"
TENCENT_SOURCE_ID = "tencent-local-monitor-v1"
CHINA = timezone(timedelta(hours=8))
SOURCE_CLOCK_POLICY = "source-clock-skew-60s/v1"
SOURCE_CLOCK_SKEW = timedelta(seconds=60)
FIELDS = "f12,f14,f3,f2,f15,f16,f17,f4,f8,f10,f9,f5,f6,f18,f20,f21,f13,f124,f297"
CONFIG_KEYS = {
    "contract",
    "port",
    "python",
    "script",
    "script_sha256",
    "environment_manifest",
    "environment_manifest_sha256",
    "symbols",
    "outbound_proxy",
}
PUBLIC_ERRORS = {
    "INTRADAY_SOURCE_UNAVAILABLE",
    "INTRADAY_SOURCE_INVALID",
    "INTRADAY_SOURCE_CLOCK_INVALID",
    "INTRADAY_SOURCE_STALE",
    "INTRADAY_SOURCE_DENIED",
    "INTRADAY_SOURCE_RATE_LIMITED",
}


def admit_symbols(symbols, *, expanded=False):
    """An explicit selection, never discovery or an implicit provider fallback.

    The original stock and ETF stay first. Only up to five additional ordinary
    SH/SZ A-share identifiers are admitted; their listing/risk evidence belongs
    to the separately reviewed stock universe, not this code-prefix check.
    """
    require(type(symbols) is list and all(type(item) is str for item in symbols))
    require(type(expanded) is bool)
    if not expanded:
        require(symbols == SYMBOLS)
    else:
        require(2 <= len(symbols) <= 7 and symbols[:2] == SYMBOLS)
        require(len(set(symbols)) == len(symbols))
        require(
            all(
                re.fullmatch(
                    r"1\.(?:600|601|603|605|688)[0-9]{3}|0\.(?:000|001|002|003|300|301)[0-9]{3}",
                    item,
                )
                for item in symbols[2:]
            )
        )
    return list(symbols)


def tencent_selection(symbols):
    selected = admit_symbols(symbols, expanded=True)
    mapping = {}
    for secid in selected:
        venue = "SH" if secid[0] == "1" else "SZ"
        code = secid[2:]
        wire = venue.lower() + code
        mapping[wire] = IDENTITIES.get(secid, f"STOCK:{venue}.{code}")
    return selected, mapping


def tencent_url(symbols):
    _, mapping = tencent_selection(symbols)
    return "https://qt.gtimg.cn/q=" + ",".join(mapping)


def candidate_reference(value):
    require(type(value) is dict and set(value) == {"root", "config_sha256"})
    require(type(value["root"]) is str and Path(value["root"]).is_absolute())
    require(not value["root"].startswith(("\\\\", "//")))
    require(
        type(value["config_sha256"]) is str
        and re.fullmatch(r"[0-9a-f]{64}", value["config_sha256"])
    )
    return dict(value)


class CandidateSelection:
    """Read one explicitly approved mutable manifest; never discover symbols or IO a source."""

    def __init__(self, control, reference, *, clock=None):
        self.control = control
        self.reference = candidate_reference(reference)
        self.root = control._private(Path(self.reference["root"]))
        self.clock = clock or (lambda: datetime.now(UTC))
        self.evidence = None
        self._configuration()

    def _read(self, path, *, missing=False):
        self.control._unlinked(path)
        try:
            before = path.lstat()
        except FileNotFoundError:
            require(missing)
            return None
        require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1)
        require(not getattr(before, "st_file_attributes", 0) & 0x400)
        require(0 < before.st_size <= 32768)
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            raw = stream.read(32769)
            after = os.fstat(stream.fileno())
        later = path.lstat()

        def stamp(info):
            return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink

        require(not getattr(later, "st_file_attributes", 0) & 0x400)
        require(stamp(before) == stamp(opened) == stamp(after) == stamp(later))
        require(len(raw) == before.st_size)
        return raw, strict_json(raw)

    def _configuration(self):
        self.control._private(self.root)
        raw, config = self._read(self.root / "runtime.json")
        require(hashlib.sha256(raw).hexdigest() == self.reference["config_sha256"])
        require(
            type(config) is dict
            and set(config)
            == {
                "contract",
                "root",
                "source_id",
                "review_id",
                "universe",
                "collect_after_local",
                "collection_enabled",
            }
        )
        require(
            config["contract"] == "opportunities-runtime-config/v1"
            and config["root"] == str(self.root)
            and config["source_id"] == "baostock-stock-opportunities-v1"
            and type(config["review_id"]) is str
            and re.fullmatch(r"[0-9a-f]{64}", config["review_id"])
            and config["universe"] == "sse50"
            and config["collect_after_local"] == "18:30"
            and type(config["collection_enabled"]) is bool
        )

    def read(self):
        self.evidence = None
        self._configuration()
        value = self._read(self.root / "quote-selection.json", missing=True)
        if value is None:
            self.evidence = {"status": "missing", "requested_symbols": list(SYMBOLS)}
            return list(SYMBOLS)
        raw, manifest = value
        require(
            type(manifest) is dict
            and set(manifest) == {"contract", "analysis_id", "created_at", "valid_until", "symbols"}
        )
        require(manifest["contract"] == "opportunities-quote-selection/v1")
        require(
            type(manifest["analysis_id"]) is str
            and re.fullmatch(r"[0-9a-f]{64}", manifest["analysis_id"])
        )
        created = CadenceStore._instant(manifest["created_at"])
        expiry = CadenceStore._instant(manifest["valid_until"])
        now = self.clock()
        require(isinstance(now, datetime) and now.utcoffset() == timedelta(0))
        require(created <= now and created < expiry)
        symbols = admit_symbols(manifest["symbols"], expanded=True)
        # This version is deliberately SSE50-only. Wider venues need a new
        # explicitly reviewed universe/configuration, not code-prefix discovery.
        require(all(item.startswith("1.") for item in symbols))
        selected = symbols if now < expiry else list(SYMBOLS)
        self.evidence = {
            "status": "current" if now < expiry else "expired",
            "manifest_sha256": hashlib.sha256(raw).hexdigest(),
            "manifest_original": raw.decode("utf-8"),
            "requested_symbols": selected,
        }
        return selected


SUMMARY_KEYS = {
    "provider",
    "attempts",
    "successes",
    "failures",
    "last_attempt_at",
    "last_received_at",
    "last_success_at",
    "last_error_code",
    "last_http_status",
    "blocked",
    "retry_at",
    "failure_layers",
    "failure_category",
}
CADENCE_CAP = 2048
CADENCE_BYTES = 64 * 1024 * 1024
_CADENCE_RETAINED = []


def public_error(code):
    if code in PUBLIC_ERRORS:
        return code
    return {
        "EFINANCE_NETWORK_UNAVAILABLE": "INTRADAY_SOURCE_UNAVAILABLE",
        "EFINANCE_HTTP_UNAVAILABLE": "INTRADAY_SOURCE_UNAVAILABLE",
        "EFINANCE_REQUEST_TIMEOUT": "INTRADAY_SOURCE_UNAVAILABLE",
        "EFINANCE_SOCKET_UNAVAILABLE": "INTRADAY_SOURCE_UNAVAILABLE",
        "EFINANCE_SAMPLING_WAIT": "INTRADAY_SOURCE_UNAVAILABLE",
        "EFINANCE_UPSTREAM_DENIED": "INTRADAY_SOURCE_DENIED",
        "EFINANCE_CADENCE_UNCONFIRMED": "INTRADAY_SOURCE_UNAVAILABLE",
    }.get(code, "INTRADAY_SOURCE_INVALID")


class RelayRejected(ValueError):
    def __init__(self, code="EFINANCE_RELAY_UNAVAILABLE"):
        self.code = code
        super().__init__(code)


def require(value, code="EFINANCE_RELAY_UNAVAILABLE"):
    if not value:
        raise RelayRejected(code)


def encode(value):
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def strict_json(raw, *, decimals=False):
    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result)
            result[key] = value
        return result

    def invalid(_value):
        raise RelayRejected()

    return json.loads(
        raw,
        object_pairs_hook=pairs,
        parse_constant=invalid,
        parse_float=Decimal if decimals else float,
    )


def failure_layers(error):
    """Only closed error kinds and numeric OS diagnostics; no exception text."""
    permitted = {
        "TimeoutError",
        "SSLError",
        "SSLCertVerificationError",
        "gaierror",
        "ConnectionRefusedError",
        "ConnectionResetError",
        "BrokenPipeError",
        "URLError",
        "OSError",
        "HTTPError",
        "RemoteDisconnected",
        "IncompleteRead",
    }
    result, seen = [], set()
    while isinstance(error, BaseException) and id(error) not in seen and len(result) < 4:
        seen.add(id(error))
        kind = type(error).__name__
        item = {"kind": kind if kind in permitted else "other"}
        for key in ("errno", "winerror"):
            value = getattr(error, key, None)
            if type(value) is int and -(2**31) <= value < 2**32:
                item[key] = value
        result.append(item)
        reason = getattr(error, "reason", None)
        error = (
            reason if isinstance(reason, BaseException) else error.__cause__ or error.__context__
        )
    return result


def load_control():
    """Reuse only the stdlib Windows control helpers, outside the SDK environment."""
    source = Path(__file__).resolve().parents[1] / "backend/src/laicai/platform/local_control.py"
    spec = importlib.util.spec_from_file_location("monitor_relay_private_control", source)
    require(spec is not None and spec.loader is not None)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def admit_config(control, directory, config):
    directory = control._private(Path(directory))
    require(control._same_path(config, directory / "config.json"))
    value, _ = control._read(directory / "config.json")
    control.closed(value, {"contract", "run_id", "nonce", "host", "relay", "config_sha256"})
    require(value["contract"] == "monitor-relay-launch/v1")
    require(type(value["run_id"]) is str and re.fullmatch(r"[0-9a-f]{32}", value["run_id"]))
    require(directory.name == "relay" and directory.parent.name == value["run_id"])
    require(type(value["nonce"]) is str and re.fullmatch(r"[0-9a-f]{64}", value["nonce"]))
    control._native(value["host"])
    relay = value["relay"]
    require(type(relay) is dict)
    v2 = relay.get("contract") == "monitor-local-quote-relay-config/v2"
    v3 = relay.get("contract") == EXPANDED_CONFIG
    v4 = relay.get("contract") == DYNAMIC_CONFIG
    control.closed(
        relay,
        CONFIG_KEYS
        | ({"provider"} if v2 or v3 or v4 else set())
        | ({"candidate_selection"} if v4 else set()),
    )
    require(v2 or v3 or v4 or relay["contract"] == "monitor-efinance-relay-config/v1")
    if v2 or v3 or v4:
        require(type(relay["provider"]) is str and relay["provider"] in {"efinance", "tencent"})
    if v3 or v4:
        require(relay["provider"] == "tencent")
    if v4:
        candidate_reference(relay["candidate_selection"])
    require(type(relay["port"]) is int and 1024 <= relay["port"] <= 65535)
    admit_symbols(relay["symbols"], expanded=v3)
    for key in ("script_sha256", "environment_manifest_sha256"):
        require(type(relay[key]) is str and re.fullmatch(r"[0-9a-f]{64}", relay[key]))
    for key in ("python", "script", "environment_manifest"):
        require(type(relay[key]) is str)
        control._unlinked(Path(relay[key]))
    require(control._same_path(relay["python"], sys.executable))
    require(control._same_path(relay["script"], Path(__file__).absolute()))
    require(hashlib.sha256(Path(__file__).read_bytes()).hexdigest() == relay["script_sha256"])
    require(value["config_sha256"] == hashlib.sha256(control.encode(relay)).hexdigest())
    proxy = relay["outbound_proxy"]
    if proxy is not None:
        require(type(proxy) is str)
        match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", proxy)
        require(match is not None and 1 <= int(match[1]) <= 65535)
    return directory, value


def admit_stop(control, value, launch, ready_sha):
    expected = {key: launch[key] for key in ("run_id", "nonce", "config_sha256")}
    expected.update(contract="monitor-relay-stop/v1", ready_sha256=ready_sha)
    require(control.encode(value) == control.encode(expected))


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def make_opener(proxy):
    # An explicit empty ProxyHandler defeats environment proxies and Windows
    # registry proxy discovery. HTTPS retains the standard certificate checks.
    proxies = {} if proxy is None else {"http": proxy, "https": proxy}
    return urllib.request.build_opener(
        urllib.request.ProxyHandler(proxies),
        NoRedirect(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()),
    )


class SDKResponse:
    def __init__(self, body):
        self.body = body

    def json(self):
        return strict_json(self.body)


class CadenceLease:
    """One non-inherited Windows file handle owns this private source journal."""

    def __init__(self, control, path):
        self.handle, self.close_attempted = None, False
        control._unlinked(path)
        w, kernel, _ = control._windows()
        self.kernel = kernel
        kernel.CreateFileW.argtypes = [
            w.LPCWSTR,
            w.DWORD,
            w.DWORD,
            ctypes.c_void_p,
            w.DWORD,
            w.DWORD,
            w.HANDLE,
        ]
        kernel.CreateFileW.restype = w.HANDLE
        kernel.CloseHandle.argtypes = [w.HANDLE]
        kernel.CloseHandle.restype = w.BOOL
        handle = kernel.CreateFileW(str(path), 0xC0000000, 0, None, 4, 0x200080, None)
        require(handle not in (None, ctypes.c_void_p(-1).value), "EFINANCE_CADENCE_UNCONFIRMED")
        self.handle = handle
        try:

            class Information(ctypes.Structure):
                _fields_ = [
                    ("attributes", w.DWORD),
                    ("created", w.FILETIME),
                    ("accessed", w.FILETIME),
                    ("written", w.FILETIME),
                    ("volume", w.DWORD),
                    ("size_high", w.DWORD),
                    ("size_low", w.DWORD),
                    ("links", w.DWORD),
                    ("index_high", w.DWORD),
                    ("index_low", w.DWORD),
                ]

            kernel.GetFileInformationByHandle.argtypes = [w.HANDLE, ctypes.POINTER(Information)]
            kernel.GetFileInformationByHandle.restype = w.BOOL
            info = Information()
            require(kernel.GetFileInformationByHandle(handle, ctypes.byref(info)))
            require(not info.attributes & (0x400 | 0x10) and info.links == 1)
            require(info.size_high == info.size_low == 0)
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.handle is not None:
            require(not self.close_attempted, "EFINANCE_CADENCE_UNCONFIRMED")
            self.close_attempted = True
            if not self.kernel.CloseHandle(self.handle):
                _CADENCE_RETAINED.append(self)
                raise RelayRejected("EFINANCE_CADENCE_UNCONFIRMED")
            self.handle = None


class CadenceStore:
    """Immutable source intents/restrictions; never stores quotes or freshness.

    The OS lease spans the whole relay lifetime. The replaceable head is only a
    hash checkpoint: an interrupted publication or missing tail fails closed.
    Each activation has its own monotonic epoch and conservative 300s cooldown.
    """

    def __init__(
        self,
        control,
        directory,
        *,
        profile_root,
        provider,
        symbols=SYMBOLS,
        selection_version=1,
        dynamic_selection=False,
        clock=None,
        monotonic_ns=None,
        lease_factory=CadenceLease,
    ):
        self.control = control
        self.clock = clock or (lambda: datetime.now(UTC))
        self.monotonic_ns = monotonic_ns or time.monotonic_ns
        self.failed = False
        self.lease = None
        self.journal = None
        self.journal_close_attempted = False
        self.count = self.total = 0
        self.tail_offset = 0
        self.tail = None
        self.epoch = self.pending = self.halt = None
        self.last_wall = self.last_mono = None
        self.not_before = None
        self.mono_before = 0
        self.blocked = False
        self.retry_at = None
        require(provider in {"efinance", "tencent"})
        require(type(selection_version) is int and selection_version in (1, 2))
        require(selection_version == 1 or provider == "tencent")
        require(type(dynamic_selection) is bool)
        require(not dynamic_selection or selection_version == 2 and symbols == SYMBOLS)
        self.requested_symbols = admit_symbols(symbols, expanded=selection_version == 2)
        self.selection_version = selection_version
        self.dynamic_selection = dynamic_selection
        self.active_symbols = None
        root = control._private(Path(profile_root))
        require(control._same_path(directory, root / "source-cadence"))
        self.directory = control._private(Path(directory), create=not Path(directory).exists())
        self.journal_path = self.directory / "journal.jsonl"
        try:
            self.lease = lease_factory(control, self.directory / "producer.lock")
            path = self.directory / "binding.json"
            first_binding = not path.exists()
            require(first_binding or self.journal_path.is_file())
            binding = {
                "contract": "monitor-source-cadence-binding/v1",
                "profile_root": str(root),
                "provider": provider,
                # This immutable v1 selection is the original quota anchor.
                # Expansions share its original provider/key/lease/restrictions;
                # the actual epoch's selection is explicit in activation/v2.
                "symbols": list(SYMBOLS),
            }
            self.source_key = hashlib.sha256(encode(binding)).hexdigest()
            binding["source_key"] = self.source_key
            self.binding = binding
            if path.exists():
                require(self._read(path)[0] == binding)
            else:
                require(not (self.directory / "head.json").exists())
                require(not self.journal_path.exists())
                self._new_file(path, encode(binding))
                self._new_file(self.journal_path, b"")
            control._unlinked(self.journal_path)
            self.journal = self.journal_path.open("r+b", buffering=128 * 1024)
            os.set_inheritable(self.journal.fileno(), False)
            info = os.fstat(self.journal.fileno())
            self.journal_id = info.st_dev, info.st_ino
            self.directory_id = self._file_id(self.directory)
            self._load()
            require(first_binding or self.count > 0)
            require(self.directory_id == self._file_id(self.directory))
            self.journal_stamp = self._journal_info()
            self.head_id = self._file_id(self.directory / "head.json") if self.count else None
            wall, mono = self._clock()
            epoch = uuid4().hex
            before = max(wall + timedelta(seconds=300), self.not_before or wall)
            selection = (
                {"requested_symbols": self.requested_symbols} if selection_version == 2 else {}
            )
            self._append(
                "activation", wall, mono, epoch=epoch, not_before=before.isoformat(), **selection
            )
        except BaseException:
            self.failed = True
            if self.lease is not None:
                self.close()
            raise RelayRejected("EFINANCE_CADENCE_UNCONFIRMED") from None

    @staticmethod
    def _instant(value):
        require(type(value) is str and len(value) <= 32)
        parsed = datetime.fromisoformat(value)
        require(parsed.utcoffset() == timedelta(0))
        return parsed

    @staticmethod
    def _mono(value):
        require(type(value) is str and re.fullmatch(r"0|[1-9][0-9]{0,24}", value))
        return int(value)

    @staticmethod
    def _duration_ns(delta):
        return (delta.days * 86400 + delta.seconds) * 10**9 + delta.microseconds * 1000

    def _clock(self):
        wall, mono = self.clock(), self.monotonic_ns()
        require(isinstance(wall, datetime) and wall.utcoffset() == timedelta(0))
        require(type(mono) is int and 0 <= mono < 10**25)
        return wall, mono

    def _new_file(self, path, raw):
        self.control._unlinked(path)
        with path.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())

    @staticmethod
    def _file_id(path):
        info = path.stat()
        return info.st_dev, info.st_ino

    def _admit_current(self):
        self.control._private(self.directory)
        require(self._file_id(self.directory) == self.directory_id)
        require(self._journal_info() == self.journal_stamp)
        require(self._read(self.directory / "binding.json")[0] == self.binding)
        head = self.directory / "head.json"
        if self.count:
            require(self._file_id(head) == self.head_id)
            require(encode(self._read(head)[0]) == encode(self._head(self.count - 1, self.tail)))
            self.journal.seek(self.tail_offset)
            tail = self.journal.read(self.total - self.tail_offset)
            require(tail.endswith(b"\n") and hashlib.sha256(tail[:-1]).hexdigest() == self.tail)
        else:
            require(not head.exists())

    def _read(self, path):
        # The private parent directories were admitted once under the exclusive
        # source lease. Rewalk neither every ancestor nor the journal per call;
        # still bind each bounded open to its original non-link file identity.
        require(path.parent == self.directory)
        before = path.lstat()
        require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1)
        require(not getattr(before, "st_file_attributes", 0) & 0x400)
        require(0 < before.st_size <= CADENCE_CAP)
        with path.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            raw = stream.read(CADENCE_CAP + 1)
            after = os.fstat(stream.fileno())

        def identity(info):
            return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink

        later = path.lstat()
        require(not getattr(later, "st_file_attributes", 0) & 0x400)
        require(identity(before) == identity(opened) == identity(after) == identity(later))
        require(len(raw) == before.st_size and len(raw) <= CADENCE_CAP)
        return strict_json(raw), hashlib.sha256(raw).hexdigest(), len(raw)

    def _journal_info(self):
        opened = os.fstat(self.journal.fileno())
        found = self.journal_path.lstat()
        require(stat.S_ISREG(opened.st_mode) and opened.st_nlink == found.st_nlink == 1)
        require(not getattr(found, "st_file_attributes", 0) & 0x400)
        require((opened.st_dev, opened.st_ino) == (found.st_dev, found.st_ino) == self.journal_id)
        require(opened.st_size == found.st_size and opened.st_mtime_ns == found.st_mtime_ns)
        return opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns

    def _load(self):
        allowed = {"producer.lock", "binding.json", "head.json", "journal.jsonl"}
        for number, path in enumerate(self.directory.iterdir(), 1):
            require(number <= len(allowed) and path.name in allowed)
        original = self._journal_info()
        require(original[2] <= CADENCE_BYTES)
        self.journal.seek(0)
        while True:
            line = self.journal.readline(CADENCE_CAP + 2)
            if not line:
                break
            require(line.endswith(b"\n") and len(line) <= CADENCE_CAP + 1)
            self.tail_offset = self.total
            self.total += len(line)
            require(self.total <= CADENCE_BYTES)
            self._apply(strict_json(line[:-1]))
            self.tail = hashlib.sha256(line[:-1]).hexdigest()
            self.count += 1
        require(self.total == original[2] and self._journal_info() == original)
        head = self.directory / "head.json"
        if self.count:
            require(encode(self._read(head)[0]) == encode(self._head(self.count - 1, self.tail)))
        else:
            require(not head.exists())

    def _head(self, sequence, digest, *, journal_bytes=None, tail_offset=None):
        return {
            "contract": "monitor-source-cadence-head/v1",
            "source_key": self.source_key,
            "sequence": sequence,
            "record_sha256": digest,
            "journal_bytes": self.total if journal_bytes is None else journal_bytes,
            "tail_offset": self.tail_offset if tail_offset is None else tail_offset,
        }

    def _apply(self, value):
        common = {
            "contract",
            "source_key",
            "sequence",
            "previous_sha256",
            "kind",
            "epoch",
            "recorded_at",
            "monotonic_ns",
        }
        extras = {
            "activation": {"not_before"},
            "attempt": {"attempt_id", "not_before"},
            "restriction": {"attempt_id", "restriction", "http_status", "not_before"},
            "halt": {"reason"},
        }
        require(type(value) is dict and value.get("kind") in extras)
        kind = value["kind"]
        v2 = value.get("contract") == "monitor-source-cadence-record/v2"
        if v2:
            require(kind in {"activation", "attempt"} and self.binding["provider"] == "tencent")
            extras[kind] = extras[kind] | {"requested_symbols"}
        require(set(value) == common | extras[kind])
        require(v2 or value["contract"] == "monitor-source-cadence-record/v1")
        require(value["source_key"] == self.source_key and type(value["sequence"]) is int)
        require(value["sequence"] == self.count and value["previous_sha256"] == self.tail)
        wall, mono = self._instant(value["recorded_at"]), self._mono(value["monotonic_ns"])
        epoch = value["epoch"]
        require(type(epoch) is str and re.fullmatch(r"[0-9a-f]{32}", epoch))
        if kind == "activation":
            self.active_symbols = (
                admit_symbols(value["requested_symbols"], expanded=True) if v2 else list(SYMBOLS)
            )
            require(epoch != self.epoch)
            before = self._instant(value["not_before"])
            require(before == max(wall + timedelta(seconds=300), self.not_before or wall))
            self.epoch = epoch
            self.not_before = before
            self.mono_before = mono + self._duration_ns(before - wall)
        else:
            require(self.epoch == epoch and self.last_wall is not None)
            require(wall >= self.last_wall and mono >= self.last_mono)
            if kind == "attempt":
                if v2:
                    admit_symbols(value["requested_symbols"], expanded=True)
                require(not self.blocked and self.pending is None and self.halt is None)
                require(wall >= self.not_before and mono >= self.mono_before)
                require(
                    type(value["attempt_id"]) is str
                    and re.fullmatch(r"[0-9a-f]{32}", value["attempt_id"])
                )
                before = self._instant(value["not_before"])
                require(before == wall + timedelta(seconds=300))
                self.pending = value["attempt_id"]
                self.not_before, self.mono_before = before, mono + 300 * 10**9
                self.retry_at = None
            elif kind == "restriction":
                require(self.pending is not None and value["attempt_id"] == self.pending)
                status, restriction = value["http_status"], value["restriction"]
                require(status is None or type(status) is int and 100 <= status <= 599)
                if restriction == "denied":
                    require(status in (401, 403, 407, 451) and value["not_before"] is None)
                    self.blocked = True
                elif restriction == "rate_limited":
                    require(status == 429)
                    before = self._instant(value["not_before"])
                    require(before >= wall + timedelta(seconds=300))
                    self.not_before = max(self.not_before, before)
                    self.mono_before = max(
                        self.mono_before, mono + self._duration_ns(before - wall)
                    )
                    self.retry_at = before.isoformat()
                else:
                    require(restriction == "none" and status not in (401, 403, 407, 451, 429))
                    require(value["not_before"] is None)
                self.pending = None
            else:
                require(value["reason"] == "clock_regression")
                self.halt = value["reason"]
        self.last_wall, self.last_mono = wall, mono

    def _append(self, kind, wall, mono, **extra):
        require(not self.failed and self.lease is not None)
        value = {
            "contract": "monitor-source-cadence-record/v2"
            if kind in {"activation", "attempt"} and "requested_symbols" in extra
            else "monitor-source-cadence-record/v1",
            "source_key": self.source_key,
            "sequence": self.count,
            "previous_sha256": self.tail,
            "kind": kind,
            "epoch": extra.pop("epoch", self.epoch),
            "recorded_at": wall.isoformat(),
            "monotonic_ns": str(mono),
            **extra,
        }
        raw = encode(value)
        line = raw + b"\n"
        digest = hashlib.sha256(raw).hexdigest()
        try:
            require(len(raw) <= CADENCE_CAP and self.total + len(line) <= CADENCE_BYTES)
            self._admit_current()
            head = self._head(
                self.count, digest, journal_bytes=self.total + len(line), tail_offset=self.total
            )
            self._new_file(self.directory / "record.pending", line)
            self._new_file(self.directory / "head.pending", encode(head))
            self.journal.seek(self.total)
            require(self.journal.write(line) == len(line))
            self.journal.flush()
            os.fsync(self.journal.fileno())
            require(self._journal_info()[2] == self.total + len(line))
            self.journal.seek(self.total)
            require(self.journal.read(len(line)) == line)
            os.replace(self.directory / "head.pending", self.directory / "head.json")
            require(encode(self._read(self.directory / "head.json")[0]) == encode(head))
            (self.directory / "record.pending").unlink()
            self._apply(value)
            self.tail_offset = self.total
            self.tail, self.count, self.total = digest, self.count + 1, self.total + len(line)
            self.journal_stamp = self._journal_info()
            self.head_id = self._file_id(self.directory / "head.json")
        except BaseException:
            self.failed = True
            raise RelayRejected("EFINANCE_CADENCE_UNCONFIRMED") from None

    def check(self, provider):
        require(
            not self.failed and self.lease is not None and provider == self.binding["provider"],
            "EFINANCE_CADENCE_UNCONFIRMED",
        )
        require(self.active_symbols == self.requested_symbols, "EFINANCE_CADENCE_UNCONFIRMED")
        try:
            wall, mono = self._clock()
            if wall < self.last_wall or mono < self.last_mono:
                self._append("halt", self.last_wall, self.last_mono, reason="clock_regression")
            require(self.halt is None and self.pending is None, "EFINANCE_CADENCE_UNCONFIRMED")
            self.last_wall, self.last_mono = wall, mono
            require(not self.blocked, "EFINANCE_UPSTREAM_DENIED")
            require(
                wall >= self.not_before and mono >= self.mono_before,
                "INTRADAY_SOURCE_RATE_LIMITED"
                if self.retry_at and wall < self._instant(self.retry_at)
                else "EFINANCE_SAMPLING_WAIT",
            )
            return wall, mono
        except RelayRejected as exc:
            if exc.code not in {
                "EFINANCE_SAMPLING_WAIT",
                "INTRADAY_SOURCE_RATE_LIMITED",
                "EFINANCE_UPSTREAM_DENIED",
                "EFINANCE_CADENCE_UNCONFIRMED",
            }:
                self.failed = True
                raise RelayRejected("EFINANCE_CADENCE_UNCONFIRMED") from None
            raise
        except BaseException:
            self.failed = True
            raise RelayRejected("EFINANCE_CADENCE_UNCONFIRMED") from None

    def reserve(self, provider, *, symbols=None):
        wall, mono = self.check(provider)
        if self.dynamic_selection:
            selection = {"requested_symbols": admit_symbols(symbols, expanded=True)}
        else:
            require(symbols is None or symbols == self.requested_symbols)
            selection = {}
        identity = uuid4().hex
        self._append(
            "attempt",
            wall,
            mono,
            attempt_id=identity,
            not_before=(wall + timedelta(seconds=300)).isoformat(),
            **selection,
        )
        return identity, wall.isoformat()

    def restrict(self, identity, status, retry_at=None):
        require(not self.failed and identity == self.pending, "EFINANCE_CADENCE_UNCONFIRMED")
        wall, mono = self._clock()
        if wall < self.last_wall or mono < self.last_mono:
            self._append("halt", self.last_wall, self.last_mono, reason="clock_regression")
            raise RelayRejected("EFINANCE_CADENCE_UNCONFIRMED")
        kind = (
            "denied"
            if status in (401, 403, 407, 451)
            else "rate_limited"
            if status == 429
            else "none"
        )
        before = (
            max(wall + timedelta(seconds=300), self._instant(retry_at)) if status == 429 else None
        )
        self._append(
            "restriction",
            wall,
            mono,
            attempt_id=identity,
            restriction=kind,
            http_status=status,
            not_before=None if before is None else before.isoformat(),
        )
        return self.retry_at

    def finish(self, identity, status):
        require(not self.failed and self.halt is None, "EFINANCE_CADENCE_UNCONFIRMED")
        if self.pending is not None:
            self.restrict(identity, status)

    def close(self):
        if self.journal is not None:
            require(not self.journal_close_attempted, "EFINANCE_CADENCE_UNCONFIRMED")
            self.journal_close_attempted = True
            try:
                self.journal.close()
            except BaseException:
                self.failed = True
                _CADENCE_RETAINED.append(self)
                raise RelayRejected("EFINANCE_CADENCE_UNCONFIRMED") from None
            self.journal = None
        if self.lease is not None:
            self.lease.close()
            self.lease = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


class CaptureStore:
    def __init__(self, control, directory, binding=None):
        self.control, self.directory, self.count = control, directory, 0
        self.binding = binding

    def begin(self):
        self.count += 1
        if self.count > 4:
            return None
        parent = self.directory / "captures"
        parent = self.control._private(parent, create=not parent.exists())
        return self.control._private(parent / uuid4().hex, create=True)

    def finish(self, target, metadata, body):
        if target is None:
            return
        if body is not None:
            with (target / "response-body.bin").open("xb") as stream:
                stream.write(body)
            metadata["body_sha256"] = hashlib.sha256(body).hexdigest()
            metadata["body_bytes"] = len(body)
        with (target / "observation.json").open("xb") as stream:
            stream.write(encode(metadata))

    def summary(self, value):
        """Only this latest operational summary is replaceable; captures never are."""
        require(type(value) is dict and set(value) == SUMMARY_KEYS)
        require(value["provider"] in {"efinance", "tencent"})
        for key in ("attempts", "successes", "failures"):
            require(type(value[key]) is int and 0 <= value[key] <= 2**53 - 1)
        require(type(value["blocked"]) is bool)
        require(value["last_error_code"] is None or value["last_error_code"] in PUBLIC_ERRORS)
        require(
            value["last_http_status"] is None
            or (type(value["last_http_status"]) is int and 100 <= value["last_http_status"] <= 599)
        )
        require(value["failure_category"] in {None, "network", "http", "body", "clock"})
        for key in ("last_attempt_at", "last_received_at", "last_success_at", "retry_at"):
            if value[key] is not None:
                require(type(value[key]) is str and len(value[key]) <= 32)
                self.control.clock(value[key])
        require(type(value["failure_layers"]) is list and len(value["failure_layers"]) <= 4)
        for layer in value["failure_layers"]:
            require(type(layer) is dict and set(layer) <= {"kind", "errno", "winerror"})
            require(
                "kind" in layer
                and layer["kind"]
                in {
                    "TimeoutError",
                    "SSLError",
                    "SSLCertVerificationError",
                    "gaierror",
                    "ConnectionRefusedError",
                    "ConnectionResetError",
                    "BrokenPipeError",
                    "URLError",
                    "OSError",
                    "HTTPError",
                    "RemoteDisconnected",
                    "IncompleteRead",
                    "other",
                }
            )
            require(all(type(number) is int for key, number in layer.items() if key != "kind"))
        self.control._private(self.directory)
        target = self.directory / "summary.json"
        self.control._unlinked(target)
        expected = dict(value, contract="monitor-relay-summary/v1")
        if self.binding is not None:
            expected.update(
                run_id=self.binding["run_id"], config_sha256=self.binding["config_sha256"]
            )
        if target.exists():
            old, _ = self.control._read(target)
            require(type(old) is dict and set(old) == set(expected))
            for key in ("contract", "provider", "run_id", "config_sha256"):
                if key in expected:
                    require(old[key] == expected[key])
        raw = self.control.encode(expected)
        # A failed replacement retains at most one unknown pending original;
        # later writes cannot grow a directory of abandoned summary attempts.
        temporary = self.directory / "summary.pending"
        self.control._unlinked(temporary)
        with temporary.open("xb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
        require(target.read_bytes() == raw)


class BoundedTransport:
    """One HTTPS operation per SDK call; no retries, redirects or ambient proxy."""

    def __init__(
        self,
        proxy,
        captures,
        *,
        opener=None,
        clock=None,
        monotonic=None,
        read_timeout=None,
        cadence=None,
        symbols=SYMBOLS,
    ):
        self.opener = make_opener(proxy) if opener is None else opener
        self.captures = captures
        self.clock = clock or (lambda: datetime.now(UTC))
        self.monotonic = monotonic or time.monotonic
        self.read_timeout = read_timeout or socket_read_timeout
        self.blocked = False
        self.raw = None
        self.received_at = None
        self.calls = 0
        self.observation = None
        self.capture = None
        self.last_attempt = None
        self.last_attempt_at = self.last_received_at = self.last_success_at = None
        self.last_error = self.last_http_status = None
        self.latest_failure_layers = []
        self.retry_at = None
        self.next_attempt = None
        self.attempts = self.successes = self.failures = 0
        self.provider = "efinance"
        self.cadence = cadence
        self.symbols = admit_symbols(symbols, expanded=True)
        self.tencent_upstream = tencent_url(self.symbols)
        self.selection_evidence = None

    def begin_batch(self):
        if self.cadence is not None:
            self.cadence.check(self.provider)
        require(not self.blocked, "EFINANCE_UPSTREAM_DENIED")
        if self.next_attempt is not None and self.monotonic() < self.next_attempt:
            raise RelayRejected("INTRADAY_SOURCE_RATE_LIMITED")
        require(
            self.last_attempt is None or self.monotonic() - self.last_attempt >= 300,
            "EFINANCE_SAMPLING_WAIT",
        )
        self.raw = self.received_at = self.observation = self.capture = None
        self.calls = 0
        self.next_attempt = self.retry_at = None

    def finish_batch(self, batch, error):
        if self.observation is not None:
            if error is not None and self.observation.get("failure_category") is None:
                self.observation["failure_category"] = (
                    "clock"
                    if public_error(error)
                    in {"INTRADAY_SOURCE_CLOCK_INVALID", "INTRADAY_SOURCE_STALE"}
                    else "body"
                )
            value = dict(self.observation)
            value.update(batch=batch, error_code=error)
            self.captures.finish(self.capture, value, self.raw)
            self.last_error = None if error is None else public_error(error)
            if self.received_at is not None:
                self.last_received_at = self.received_at.isoformat()
            if error is None:
                self.successes = min(self.successes + 1, 2**53 - 1)
                self.last_success_at = self.received_at.isoformat()
            else:
                self.failures = min(self.failures + 1, 2**53 - 1)
            self.last_http_status = self.observation["http_status"]
            self.latest_failure_layers = self.observation.get("network_failure", [])
            summary = getattr(self.captures, "summary", None)
            if summary is not None:
                summary(
                    {
                        "provider": self.provider,
                        "attempts": self.attempts,
                        "successes": self.successes,
                        "failures": self.failures,
                        "last_attempt_at": self.last_attempt_at,
                        "last_received_at": self.last_received_at,
                        "last_success_at": self.last_success_at,
                        "last_error_code": self.last_error,
                        "last_http_status": self.last_http_status,
                        "blocked": self.blocked,
                        "retry_at": self.retry_at,
                        "failure_layers": self.latest_failure_layers,
                        "failure_category": self.observation.get("failure_category"),
                    }
                )

    def rate_limit(self, value):
        now, delay = self.clock(), 300.0
        try:
            if type(value) is str:
                value = value.strip()
            if type(value) is str and re.fullmatch(r"[0-9]+", value):
                delay = max(300.0, float(value)) if len(value) <= 12 else 10**15
            elif type(value) is str:
                when = parsedate_to_datetime(value)
                if when.utcoffset() is not None:
                    delay = max(300.0, (when - now).total_seconds())
        except (ValueError, TypeError, OverflowError):
            pass
        try:
            when = now + timedelta(seconds=delay)
        except OverflowError:
            when = datetime.max.replace(tzinfo=UTC)
        delay = (when - now).total_seconds()
        self.next_attempt = self.monotonic() + delay
        self.retry_at = when.isoformat()

    def request(self, url, headers, params):
        require(self.calls == 0 and not self.blocked)
        require(
            (
                self.provider == "tencent"
                and url == self.tencent_upstream
                and headers == {}
                and not params
            )
            or (self.provider == "efinance" and url == UPSTREAM)
        )
        self.calls += 1
        self.capture = self.captures.begin()
        self.last_attempt = self.monotonic()
        self.last_attempt_at = self.clock().isoformat()
        cadence_attempt = None
        if self.cadence is not None:
            cadence_attempt, self.last_attempt_at = self.cadence.reserve(
                self.provider,
                **({"symbols": self.symbols} if self.cadence.dynamic_selection else {}),
            )
        self.attempts = min(self.attempts + 1, 2**53 - 1)
        self.observation = {
            "contract": "efinance-relay-capture/v1",
            "provider": self.provider,
            "started_at": self.last_attempt_at,
            "url": url,
            "requested_symbols": list(self.symbols),
            "candidate_selection": self.selection_evidence,
            "params": dict(params),
            "http_status": None,
            "headers": None,
            "body_complete": False,
            "received_at": None,
            "failure_category": None,
        }
        request = urllib.request.Request(
            url + ("?" + urllib.parse.urlencode(params) if params else ""), headers=headers
        )
        deadline = self.monotonic() + 2
        try:
            try:
                response = self.opener.open(request, timeout=1.8)
            except urllib.error.HTTPError as response_error:
                response = response_error
            with response:
                status = response.status
                self.observation["http_status"] = status
                if status in (401, 403, 407, 451):
                    self.blocked = True
                    if self.cadence is not None:
                        self.cadence.restrict(cadence_attempt, status)
                if status == 429:
                    self.rate_limit(response.headers.get("Retry-After"))
                    if self.cadence is not None:
                        self.retry_at = self.cadence.restrict(
                            cadence_attempt, status, self.retry_at
                        )
                items = list(response.headers.items())
                require(
                    sum(len(key) + len(value) for key, value in items) <= 32768,
                    "EFINANCE_BODY_REJECTED",
                )
                self.observation["headers"] = [
                    [key, value]
                    for key, value in items
                    if key.lower() not in {"set-cookie", "set-cookie2"}
                ]
                self.observation["omitted_header_names"] = [
                    key for key, _ in items if key.lower() in {"set-cookie", "set-cookie2"}
                ]
                chunks, size = [], 0
                while True:
                    remaining = deadline - self.monotonic()
                    require(remaining > 0, "EFINANCE_REQUEST_TIMEOUT")
                    self.read_timeout(response, remaining)
                    chunk = response.read1(min(8192, CAP + 1 - size))
                    require(self.monotonic() <= deadline, "EFINANCE_REQUEST_TIMEOUT")
                    if not chunk:
                        break
                    size += len(chunk)
                    chunks.append(chunk)
                    self.raw = b"".join(chunks)[:CAP]
                    require(size <= CAP, "EFINANCE_BODY_REJECTED")
                body = b"".join(chunks)
                self.raw = body
                self.observation["body_complete"] = True
                self.received_at = self.clock()
                self.observation["received_at"] = self.received_at.isoformat()
                if status != 200:
                    self.observation["failure_category"] = "http"
                    raise RelayRejected(
                        "EFINANCE_UPSTREAM_DENIED"
                        if self.blocked
                        else "INTRADAY_SOURCE_RATE_LIMITED"
                        if status == 429
                        else "EFINANCE_HTTP_UNAVAILABLE"
                    )
                require(self.monotonic() <= deadline, "EFINANCE_REQUEST_TIMEOUT")
                require(
                    response.headers.get("Content-Encoding", "identity").lower() == "identity",
                    "EFINANCE_BODY_REJECTED",
                )
                return body
        except RelayRejected as exc:
            if self.observation["failure_category"] is None:
                self.observation["failure_category"] = (
                    "body" if public_error(exc.code) == "INTRADAY_SOURCE_INVALID" else "network"
                )
            if self.blocked:
                raise RelayRejected("EFINANCE_UPSTREAM_DENIED") from None
            if self.observation["http_status"] == 429:
                raise RelayRejected("INTRADAY_SOURCE_RATE_LIMITED") from None
            raise
        except Exception as exc:
            self.observation["network_failure"] = failure_layers(exc)
            self.observation["failure_category"] = "network"
            if self.blocked:
                raise RelayRejected("EFINANCE_UPSTREAM_DENIED") from None
            if self.observation["http_status"] == 429:
                raise RelayRejected("INTRADAY_SOURCE_RATE_LIMITED") from None
            raise RelayRejected("EFINANCE_NETWORK_UNAVAILABLE") from None
        finally:
            if self.cadence is not None:
                self.cadence.finish(cadence_attempt, self.observation["http_status"])


class BoundedSDKTransport(BoundedTransport):
    def get(self, url, *, headers, params):
        require(self.calls == 0 and not self.blocked)
        require(url == UPSTREAM and type(headers) is dict)
        expected = {
            "OSVersion": "14.3",
            "appVersion": "6.3.8",
            "fields": FIELDS,
            "fltt": "2",
            "plat": "Iphone",
            "product": "EFund",
            "secids": ",".join(SYMBOLS),
            "serverVersion": "6.3.6",
            "version": "6.3.8",
        }
        require(dict(params) == expected)
        body = self.request(url, headers, params)
        try:
            parsed = strict_json(body, decimals=True)
            require(type(parsed) is dict and type(parsed.get("rc")) is int and parsed["rc"] == 0)
            return SDKResponse(body)
        except Exception:
            self.observation["failure_category"] = "body"
            raise RelayRejected("EFINANCE_BODY_REJECTED") from None


def socket_read_timeout(response, remaining):
    """Use the remaining original budget, including HTTPError's extra fp layer."""
    candidates, seen = [response], set()
    while candidates and len(seen) < 12:
        item = candidates.pop()
        if id(item) in seen:
            continue
        seen.add(id(item))
        if isinstance(item, socket.socket):
            item.settimeout(min(1.8, remaining))
            return
        for name in ("fp", "raw", "_sock", "sock"):
            child = getattr(item, name, None)
            if child is not None:
                candidates.append(child)
    raise RelayRejected("EFINANCE_SOCKET_UNAVAILABLE")


def decimal_price(value):
    require(type(value) in (int, Decimal) and value > 0)
    text = format(Decimal(value), "f")
    require(re.fullmatch(r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,8})?", text))
    return text


def market_status(quote_at, trading_day, received_at):
    """Conservative quote-monitor admission, not an authoritative halt/order status.

    No SDK field proves an individual security is tradable. Fresh source clocks
    within standard SSE continuous-auction windows can be monitored; auction,
    lunch and uncertain states fail closed. No holiday calendar is invented.
    """

    def clock_require(value):
        require(value, "INTRADAY_SOURCE_CLOCK_INVALID")

    clock_require(quote_at.tzinfo is not None and received_at.tzinfo is not None)
    # Keep both original clocks. This bounds a slow host clock; it does not
    # extend quote age, trading sessions, collection cadence or alert lifetime.
    clock_require(quote_at <= received_at + SOURCE_CLOCK_SKEW)
    require(received_at - quote_at <= timedelta(days=7), "INTRADAY_SOURCE_STALE")
    quote_china, now_china = quote_at.astimezone(CHINA), received_at.astimezone(CHINA)
    clock_require(type(trading_day) is int and len(str(trading_day)) == 8)
    try:
        day = datetime.strptime(str(trading_day), "%Y%m%d").date()
    except ValueError:
        raise RelayRejected("INTRADAY_SOURCE_CLOCK_INVALID") from None
    clock_require(day == quote_china.date() and day <= now_china.date())
    minute = now_china.hour * 60 + now_china.minute
    if minute >= 15 * 60 or minute < 9 * 60 + 15:
        return "closed"

    def continuous(value):
        seconds = value.hour * 3600 + value.minute * 60 + value.second
        return 34200 <= seconds < 41400 or 46800 <= seconds < 53820

    clock_require(day == now_china.date())
    clock_require(continuous(now_china) and continuous(quote_china))
    clock_require((now_china.hour < 12) == (quote_china.hour < 12))
    require(received_at - quote_at <= timedelta(seconds=180), "INTRADAY_SOURCE_STALE")
    return "trading"


def admit_body(raw, received_at):
    require(type(raw) is bytes and 0 < len(raw) <= CAP)
    value = strict_json(raw, decimals=True)
    require(type(value) is dict and type(value.get("rc")) is int and value["rc"] == 0)
    require(type(value.get("data")) is dict)
    rows = value["data"].get("diff")
    require(type(rows) is list and len(rows) == len(SYMBOLS))
    quotes, seen = [], set()
    for row in rows:
        require(type(row) is dict and type(row.get("f13")) is int)
        require(type(row.get("f12")) is str)
        secid = str(row["f13"]) + "." + row["f12"]
        require(secid in IDENTITIES and secid not in seen)
        seen.add(secid)
        name = row.get("f14")
        require(type(name) is str and 0 < len(name) <= 80 and name.strip())
        require(not any(ord(char) < 32 or ord(char) == 127 for char in name))
        epoch = row.get("f124")
        require(type(epoch) is int and 0 < epoch < 253402300800, "INTRADAY_SOURCE_CLOCK_INVALID")
        quote_at = datetime.fromtimestamp(epoch, UTC)
        quotes.append(
            {
                "instrument_id": IDENTITIES[secid],
                "name": name,
                "price": decimal_price(row.get("f2")),
                "previous_close": decimal_price(row.get("f18")),
                "quote_at": quote_at.isoformat(),
                "market_status": market_status(quote_at, row.get("f297"), received_at),
            }
        )
    require(seen == set(SYMBOLS))
    return {
        "contract": "intraday-quotes/v2",
        "clock_policy": SOURCE_CLOCK_POLICY,
        "source_id": SOURCE_ID,
        "quotes": quotes,
    }


class Provider:
    def __init__(self, transport, sdk, getter):
        self.transport, self.sdk = transport, sdk
        getter.session = transport

    def fetch(self):
        self.transport.begin_batch()
        batch, error = None, "EFINANCE_RELAY_UNAVAILABLE"
        try:
            frame = self.sdk.stock.get_latest_quote(SYMBOLS, quote_id_mode=True)
            require(self.transport.calls == 1)
            require(len(frame) == 2 and set(frame["行情ID"].tolist()) == set(SYMBOLS))
            batch = admit_body(self.transport.raw, self.transport.received_at)
            error = None
            return batch
        except RelayRejected as exc:
            error = exc.code
            raise
        except Exception:
            error = "EFINANCE_BODY_REJECTED"
            if self.transport.raw is not None and self.transport.received_at is not None:
                try:
                    admit_body(self.transport.raw, self.transport.received_at)
                except RelayRejected as exc:
                    error = exc.code
                except Exception:
                    pass
            raise RelayRejected(error) from None
        finally:
            self.transport.finish_batch(batch, error)


def string_price(value):
    require(type(value) is str and re.fullmatch(r"(?:0|[1-9][0-9]{0,11})(?:\.[0-9]{1,8})?", value))
    require(Decimal(value) > 0)
    return value


def admit_tencent_body(raw, received_at, symbols=SYMBOLS):
    selected, mapping = tencent_selection(symbols)
    require(type(raw) is bytes and 0 < len(raw) <= CAP)
    try:
        text = raw.decode("gb18030", errors="strict")
    except UnicodeError:
        raise RelayRejected("INTRADAY_SOURCE_INVALID") from None
    lines = text.splitlines()
    require(len(lines) == len(selected))
    quotes, seen = [], set()
    for line in lines:
        require(not any(ord(char) < 32 or ord(char) == 127 for char in line))
        match = re.fullmatch(r'v_((?:sh|sz)[0-9]{6})="([^"\\\r\n]*)";', line)
        require(match is not None)
        symbol, payload = match.groups()
        require(symbol in mapping and symbol not in seen)
        seen.add(symbol)
        fields = payload.split("~")
        # This closed adapter admits the explicit ordinary-equity/ETF shape;
        # supplier schema drift withdraws the whole batch for review.
        require(
            len(fields) == 88
            and fields[0] == ("1" if symbol.startswith("sh") else "51")
            and fields[-1] == ""
        )
        require(fields[2] == symbol[2:])
        name, clock = fields[1], fields[30]
        require(0 < len(name) <= 80 and name.strip())
        require(not any(ord(char) < 32 or ord(char) == 127 for char in name))
        require(re.fullmatch(r"[0-9]{14}", clock) is not None, "INTRADAY_SOURCE_CLOCK_INVALID")
        try:
            quote_at = datetime.strptime(clock, "%Y%m%d%H%M%S").replace(tzinfo=CHINA)
        except ValueError:
            raise RelayRejected("INTRADAY_SOURCE_CLOCK_INVALID") from None
        quote_at = quote_at.astimezone(UTC)
        quotes.append(
            {
                "instrument_id": mapping[symbol],
                "name": name,
                "price": string_price(fields[3]),
                "previous_close": string_price(fields[4]),
                "quote_at": quote_at.isoformat(),
                "market_status": market_status(quote_at, int(clock[:8]), received_at),
            }
        )
    require(seen == set(mapping))
    by_id = {quote["instrument_id"]: quote for quote in quotes}
    return {
        "contract": "intraday-quotes/v2",
        "clock_policy": SOURCE_CLOCK_POLICY,
        "source_id": TENCENT_SOURCE_ID,
        "quotes": [by_id[instrument] for instrument in mapping.values()],
    }


class TencentProvider:
    def __init__(self, transport, *, selection=None):
        self.transport = transport
        self.selection = selection
        transport.provider = "tencent"
        require(
            selection is None
            or transport.cadence is not None
            and transport.cadence.dynamic_selection
        )
        if transport.cadence is not None:
            require(transport.symbols == transport.cadence.requested_symbols)

    def fetch(self):
        self.transport.begin_batch()
        batch, error = None, "INTRADAY_SOURCE_INVALID"
        try:
            if self.selection is not None:
                self.transport.symbols = self.selection.read()
                self.transport.tencent_upstream = tencent_url(self.transport.symbols)
                self.transport.selection_evidence = self.selection.evidence
            raw = self.transport.request(self.transport.tencent_upstream, {}, ())
            batch = admit_tencent_body(raw, self.transport.received_at, self.transport.symbols)
            error = None
            return batch
        except RelayRejected as exc:
            error = exc.code
            raise
        except Exception:
            raise RelayRejected("INTRADAY_SOURCE_INVALID") from None
        finally:
            self.transport.finish_batch(batch, error)


def warm_provider(
    proxy, captures, provider="efinance", *, cadence=None, symbols=SYMBOLS, selection=None
):
    require(provider in {"efinance", "tencent"})
    symbols = admit_symbols(symbols, expanded=provider == "tencent")
    if provider == "tencent":
        return TencentProvider(
            BoundedTransport(proxy, captures, cadence=cadence, symbols=symbols), selection=selection
        )
    require(selection is None)
    import importlib.metadata

    require(importlib.metadata.version("efinance") == "0.5.9")
    import efinance
    import requests
    from efinance.common import getter

    def deny_network(*_args, **_kwargs):
        raise RelayRejected()

    # Only this bounded urllib transport may perform IO. Other SDK request paths
    # remain disabled even if a future SDK helper unexpectedly attempts a search.
    requests.sessions.Session.request = deny_network
    return Provider(BoundedSDKTransport(proxy, captures, cadence=cadence), efinance, getter)


def handler_for(provider):
    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def setup(self):
            super().setup()
            self.connection.settimeout(2.5)

        def log_message(self, *_args):
            pass

        def log_error(self, *_args):
            pass

        def send_error(self, code, message=None, explain=None):
            self.reply(code, {"detail": {"code": "INTRADAY_SOURCE_INVALID"}})

        def reply(self, status, value):
            raw = encode(value)
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(raw)

        def do_GET(self):
            if (
                self.path != "/api/v1/quotes"
                or self.headers.get("Origin") is not None
                or self.headers.get("Transfer-Encoding") is not None
                or self.headers.get("Content-Length", "0") != "0"
            ):
                self.reply(404, {"detail": {"code": "INTRADAY_SOURCE_INVALID"}})
                return
            try:
                self.reply(200, provider.fetch())
            except RelayRejected as exc:
                self.reply(503, {"detail": {"code": public_error(exc.code)}})
            except Exception:
                self.reply(503, {"detail": {"code": "INTRADAY_SOURCE_UNAVAILABLE"}})

        def denied(self):
            self.reply(405, {"detail": {"code": "INTRADAY_SOURCE_INVALID"}})

        do_HEAD = do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_TRACE = denied

    return Handler


class QuietServer(http.server.HTTPServer):
    allow_reuse_address = False

    def handle_error(self, *_args):
        # Disconnects must not expose arbitrary exception text or source values.
        pass


def serve(control, directory, launch, provider):
    """Single request at a time; STOP is checked after the original request drains."""
    host = control.NativeProcess(launch["host"]["pid"])
    server = None
    try:
        require(control.encode(host.identity) == control.encode(launch["host"]))
        require(host.exit_code() == 259)
        server = QuietServer(
            ("127.0.0.1", launch["relay"]["port"]), handler_for(provider), bind_and_activate=False
        )
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            server.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        server.server_bind()
        server.server_activate()
        server.timeout = 0.1
        ready = {key: launch[key] for key in ("run_id", "nonce", "config_sha256")}
        ready.update(contract="monitor-relay-ready/v1", pid=os.getpid())
        ready_sha = control._write(directory / "ready.json", ready)
        while True:
            require(host.exit_code() == 259)
            if (directory / "STOP").exists():
                stop, _ = control._read(directory / "STOP")
                admit_stop(control, stop, launch, ready_sha)
                break
            server.handle_request()
        server.server_close()
        server = None
        host.close()
        result = {key: launch[key] for key in ("run_id", "nonce", "config_sha256")}
        result.update(
            contract="monitor-relay-result/v1",
            ready_sha256=ready_sha,
            status="stopped",
            inflight_drained=True,
        )
        control._write(directory / "result.json", result)
    finally:
        if server is not None:
            server.server_close()
        if not host.close_attempted:
            host.close()


class StaticParser(argparse.ArgumentParser):
    def error(self, _message):
        raise RelayRejected()


def main(argv=None):
    try:
        # Third-party import/fetch diagnostics never enter the product protocol.
        with open(os.devnull, "w", encoding="utf-8") as sink:
            with contextlib.redirect_stdout(sink), contextlib.redirect_stderr(sink):
                parser = StaticParser(add_help=False)
                parser.add_argument("--control-dir", required=True)
                parser.add_argument("--config", required=True)
                parser.add_argument("--cadence-dir")
                args = parser.parse_args(argv)
                control = load_control()
                directory, launch = admit_config(control, args.control_dir, args.config)
                dynamic = launch["relay"].get("contract") == DYNAMIC_CONFIG
                expanded = launch["relay"].get("contract") == EXPANDED_CONFIG or dynamic
                require(not expanded or args.cadence_dir is not None)
                captures = CaptureStore(control, directory, binding=launch)
                with contextlib.ExitStack() as resources:
                    options = {}
                    symbols = launch["relay"].get("symbols", SYMBOLS)
                    if expanded:
                        options["symbols"] = symbols
                    if args.cadence_dir is not None:
                        require(directory.parent.parent.name == "runs")
                        options["cadence"] = resources.enter_context(
                            CadenceStore(
                                control,
                                args.cadence_dir,
                                profile_root=directory.parent.parent.parent,
                                provider=launch["relay"].get("provider", "efinance"),
                                symbols=symbols,
                                selection_version=2 if expanded else 1,
                                dynamic_selection=dynamic,
                            )
                        )
                    if dynamic:
                        options["selection"] = CandidateSelection(
                            control, launch["relay"]["candidate_selection"]
                        )
                    provider = warm_provider(
                        launch["relay"]["outbound_proxy"],
                        captures,
                        launch["relay"].get("provider", "efinance"),
                        **options,
                    )
                    serve(control, directory, launch, provider)
        return 0
    except BaseException:
        sys.stderr.write("EFINANCE_RELAY_UNCONFIRMED\n")
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
