"""Current-user monitor profile and original-ticket CLI. Import performs no IO.

The bootstrap is supplied by the explicit new-cluster creation workflow. This
module never creates, migrates, adopts, upgrades or deletes a database.
"""

import argparse
import base64
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from laicai.platform import backup_schedule_windows as windows
from laicai.platform import local_control as control

BOOTSTRAP = "monitor-runtime-bootstrap/v1"
PROFILE = "monitor-runtime-profile/v1"
PROFILE_V2 = "monitor-runtime-profile/v2"
RELAY_CONFIG = "monitor-efinance-relay-config/v1"
RELAY_CONFIG_V2 = "monitor-local-quote-relay-config/v2"
RELAY_CONFIG_V3 = "monitor-local-quote-relay-config/v3"
RELAY_CONFIG_V4 = "monitor-local-quote-relay-config/v4"
RELAY_ENVIRONMENT = "monitor-relay-environment/v1"
REVISION = "0052_intraday_clock_skew"
HISTORICAL_REVISION = "0051_intraday_monitor"
KNOWN_REVISIONS = frozenset({HISTORICAL_REVISION, REVISION})
PAGES_ORIGIN = "https://yangmingsjtu.github.io"
IDENTITY_KEYS = {"database", "oid", "owner", "owner_oid", "marker", "system_identifier"}
BOOTSTRAP_KEYS = {
    "contract",
    "profile_id",
    "owner_sid",
    "repo",
    "created_at",
    "data_dir",
    "pg_bin",
    "pg_port",
    "local_port",
    "public_port",
    "identity",
    "creation",
}
PROFILE_KEYS = {
    "contract",
    "profile_id",
    "owner_sid",
    "root",
    "bootstrap_sha256",
    "static_dir",
    "static_sha256",
    "source_sha256",
    "python",
    "pg_files",
    "created_at",
    "public_origin",
}
RELAY_KEYS = {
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
PG_FILES = ("postgres.exe", "pg_ctl.exe", "pg_controldata.exe")
CONFIG_FILES = ("postgresql.conf", "postgresql.auto.conf", "pg_hba.conf", "pg_ident.conf")
SAFE_CONFIG_KEYS = {
    "max_connections",
    "shared_buffers",
    "dynamic_shared_memory_type",
    "max_wal_size",
    "min_wal_size",
    "log_file_mode",
    "log_timezone",
    "datestyle",
    "timezone",
    "lc_messages",
    "lc_monetary",
    "lc_numeric",
    "lc_time",
    "default_text_search_config",
    "listen_addresses",
    "port",
}


class RuntimeRejected(ValueError):
    def __init__(self):
        super().__init__("MONITOR_RUNTIME_UNCONFIRMED")


def require(value):
    if not value:
        raise RuntimeRejected()


def digest(value):
    return hashlib.sha256(control.encode(value)).hexdigest()


def private_root(value):
    root = control._unlinked(Path(value))
    require(control.ID.fullmatch(root.name))
    return control._private(root)


def regular_bytes(path, limit=8 * 1024 * 1024):
    path = control._unlinked(Path(path))
    before = path.stat()
    require(path.is_file() and before.st_nlink == 1 and 0 <= before.st_size <= limit)
    with path.open("rb") as stream:
        raw = stream.read(limit + 1)
        opened = os.fstat(stream.fileno())
    after = path.stat()

    def identity(item):
        return item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns

    require(identity(before) == identity(opened) == identity(after) and len(raw) == before.st_size)
    return raw


def file_sha(path):
    return hashlib.sha256(regular_bytes(path, 64 * 1024 * 1024)).hexdigest()


def relay_manifest(path):
    """A bounded, strict external-environment document, separate from controls."""
    raw = regular_bytes(path, 2 * 1024 * 1024)

    def pairs(items):
        result = {}
        for key, value in items:
            require(key not in result)
            result[key] = value
        return result

    def invalid(_value):
        raise RuntimeRejected()

    value = json.loads(raw, object_pairs_hook=pairs, parse_float=invalid, parse_constant=invalid)
    control.closed(value, {"contract", "python", "base_python", "base_python_sha256", "files"})
    require(value["contract"] == RELAY_ENVIRONMENT)
    return value, hashlib.sha256(raw).hexdigest()


def environment_catalog(environment):
    """Hash every active installed file without repeatedly walking its ancestors.

    Admission starts at one unlinked root. Each directory has fresh entry-set
    and identity witnesses around its complete recursive read; every opened
    file separately binds before/opened/after identity and single-link status.
    This is a bounded read, not an atomic filesystem snapshot or execution seal.
    """
    environment = control._unlinked(Path(environment))
    result, total, entries_seen = {}, 0, 0

    def ordinary(info, *, directory):
        require(not (getattr(info, "st_file_attributes", 0) & 0x400))
        require(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
        if not directory:
            require(info.st_nlink == 1)

    def identity(info):
        return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_nlink)

    def names(directory):
        # Do not use an error-suppressing glob, walk, or cached DirEntry stat.
        with os.scandir(directory) as stream:
            values = [item.name for item in stream]
        require(len(values) == len(set(values)))
        return sorted(values)

    def visit(directory):
        nonlocal total, entries_seen
        before = directory.lstat()
        ordinary(before, directory=True)
        original = names(directory)
        entries_seen += len(original)
        require(entries_seen <= 50000)
        for name in original:
            path = directory / name
            info = path.lstat()
            require(not (getattr(info, "st_file_attributes", 0) & 0x400))
            if stat.S_ISDIR(info.st_mode):
                if name != "__pycache__":
                    visit(path)
                continue
            ordinary(info, directory=False)
            if name.endswith(".pyc"):
                # Normal cache reads are redirected to the run's empty private
                # prefix. A legacy sourceless bytecode import is never admitted.
                try:
                    source = path.with_suffix(".py").lstat()
                except FileNotFoundError:
                    raise RuntimeRejected() from None
                ordinary(source, directory=False)
                continue
            require(len(result) < 20000 and 0 <= info.st_size <= 64 * 1024 * 1024)
            total += info.st_size
            require(total <= 512 * 1024 * 1024)
            with path.open("rb") as stream:
                # BufferedReader preallocates the requested size. Request only
                # the witnessed length plus a growth sentinel, not 64 MiB for
                # every tiny source file in the installed environment.
                raw = stream.read(info.st_size + 1)
                opened = os.fstat(stream.fileno())
            after = path.lstat()
            ordinary(opened, directory=False)
            ordinary(after, directory=False)
            require(identity(info) == identity(opened) == identity(after))
            require(len(raw) == info.st_size)
            result[path.relative_to(environment).as_posix()] = hashlib.sha256(raw).hexdigest()
        require(names(directory) == original)
        after = directory.lstat()
        ordinary(after, directory=True)
        require(identity(before) == identity(after) and before.st_mode == after.st_mode)

    visit(environment)
    control._unlinked(environment)
    return result


def relay_config_keys(value):
    require(
        type(value) is dict
        and value.get("contract")
        in {RELAY_CONFIG, RELAY_CONFIG_V2, RELAY_CONFIG_V3, RELAY_CONFIG_V4}
    )
    return (
        RELAY_KEYS
        | ({"provider"} if value["contract"] != RELAY_CONFIG else set())
        | ({"candidate_selection"} if value["contract"] == RELAY_CONFIG_V4 else set())
    )


def admit_relay(value, bootstrap, *, current=True):
    """Only a fixed local adapter and a sealed, isolated installed environment."""
    control.closed(value, relay_config_keys(value))
    if value["contract"] in {RELAY_CONFIG_V2, RELAY_CONFIG_V3, RELAY_CONFIG_V4}:
        require(type(value["provider"]) is str and value["provider"] in {"efinance", "tencent"})
    port = value["port"]
    require(type(port) is int and 1024 <= port <= 65535)
    require(port not in [bootstrap[key] for key in ("local_port", "public_port", "pg_port")])
    symbols = value["symbols"]
    require(type(symbols) is list and 1 <= len(symbols) <= 32)
    require(all(type(item) is str and re.fullmatch(r"[01]\.[0-9]{6}", item) for item in symbols))
    require(len(symbols) == len(set(symbols)))
    if value["contract"] in {RELAY_CONFIG_V3, RELAY_CONFIG_V4}:
        require(value["provider"] == "tencent")
        require(2 <= len(symbols) <= 7 and symbols[:2] == ["1.600519", "1.510300"])
        require(
            all(
                re.fullmatch(
                    r"(?:1\.(?:600|601|603|605|688)\d{3}|0\.(?:000|001|002|003|300|301)\d{3})", item
                )
                for item in symbols[2:]
            )
        )
    if value["contract"] == RELAY_CONFIG_V4:
        require(symbols == ["1.600519", "1.510300"])
        selection = control.closed(value["candidate_selection"], {"root", "config_sha256"})
        require(type(selection["root"]) is str and Path(selection["root"]).is_absolute())
        control._unlinked(Path(selection["root"]))
        require(
            type(selection["config_sha256"]) is str
            and control.HASH.fullmatch(selection["config_sha256"])
        )
        if current:
            from laicai.market.opportunities_runtime import load_configuration

            load_configuration(selection["root"], selection["config_sha256"])
    proxy = value["outbound_proxy"]
    if proxy is not None:
        require(type(proxy) is str)
        match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", proxy)
        require(match is not None and 1 <= int(match[1]) <= 65535)
    for key in ("script_sha256", "environment_manifest_sha256"):
        require(type(value[key]) is str and control.HASH.fullmatch(value[key]))
    for key in ("python", "script", "environment_manifest"):
        require(type(value[key]) is str)
        control._unlinked(Path(value[key]))
    require(control._same_path(value["script"], control.REPO / "scripts/efinance_monitor_relay.py"))
    python = Path(value["python"])
    require(python.name.lower() == "python.exe" and python.parent.name.lower() == "scripts")
    environment = python.parent.parent
    require(not control._same_path(environment, Path(sys.prefix)))
    if not current:
        return value
    require(file_sha(value["script"]) == value["script_sha256"])
    manifest, seal = relay_manifest(value["environment_manifest"])
    require(seal == value["environment_manifest_sha256"])
    require(control._same_path(manifest["python"], python))
    require(type(manifest["base_python"]) is str)
    base_python = control._unlinked(Path(manifest["base_python"]))
    require(base_python.name.lower() == "python.exe")
    require(type(manifest["base_python_sha256"]) is str)
    require(control.HASH.fullmatch(manifest["base_python_sha256"]))
    require(file_sha(base_python) == manifest["base_python_sha256"])
    files = manifest["files"]
    require(type(files) is dict and 2 <= len(files) <= 20000)
    require("pyvenv.cfg" in files and "Scripts/python.exe" in files)
    require(all(type(item) is str and control.HASH.fullmatch(item) for item in files.values()))
    require(environment_catalog(environment) == files)
    return value


def static_sha(directory):
    directory = control._unlinked(Path(directory))
    require(directory.is_dir() and not (directory / "public-monitor-config.json").exists())
    catalog = {}
    total = 0
    for path in sorted(directory.rglob("*")):
        control._unlinked(path)
        if path.is_dir():
            continue
        name = path.relative_to(directory).as_posix()
        require(
            name == "index.html"
            or re.fullmatch(
                r"assets/[A-Za-z0-9][A-Za-z0-9_.-]*\.(js|css|svg|png|webp|ico|woff2)", name
            )
        )
        raw = regular_bytes(path)
        total += len(raw)
        require(len(catalog) < 512 and total <= 32 * 1024 * 1024)
        catalog[name] = hashlib.sha256(raw).hexdigest()
    require("index.html" in catalog and any(name.endswith(".js") for name in catalog))
    return digest(catalog)


def admit_data_paths(data):
    data = control._unlinked(data)
    require(data.is_dir())
    require(not any((data / name).exists() for name in ("standby.signal", "recovery.signal")))
    require((data / "pg_tblspc").is_dir() and not any((data / "pg_tblspc").iterdir()))
    count = 0

    def walk_failed(_error):
        raise RuntimeRejected()

    for parent, directories, files in os.walk(data, followlinks=False, onerror=walk_failed):
        for name in (*directories, *files):
            path = Path(parent) / name
            require(not path.is_symlink() and not path.is_junction())
            info = path.stat()
            require(stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
            count += 1
            require(count <= 50000)


def pg_files(bootstrap):
    data, binary = Path(bootstrap["data_dir"]), Path(bootstrap["pg_bin"])
    admit_data_paths(data)
    result = {"bin/" + name: file_sha(binary / name) for name in PG_FILES}
    for name in CONFIG_FILES:
        path = data / name
        if name == "postgresql.auto.conf" and not path.exists():
            result["data/" + name] = None
            continue
        raw = regular_bytes(path, 1024 * 1024)
        if name.startswith("postgresql"):
            for line in raw.decode("utf-8").splitlines():
                active = line.strip()
                if not active or active.startswith("#"):
                    continue
                setting = re.fullmatch(r"([a-z_]+)\s*=\s*[^\r\n]+", active, re.I)
                require(setting is not None and setting[1].lower() in SAFE_CONFIG_KEYS)
        elif name == "pg_hba.conf":
            for line in raw.decode("utf-8").splitlines():
                active = line.strip()
                if active and not active.startswith("#"):
                    require(not re.match(r"include(?:_dir|_if_exists)?\b", active, re.I))
                    require("@" not in active)
        result["data/" + name] = hashlib.sha256(raw).hexdigest()
    return result


def read_bootstrap(root):
    value, seal = control._read(root / "bootstrap.json")
    control.closed(value, BOOTSTRAP_KEYS)
    require(value["contract"] == BOOTSTRAP and value["profile_id"] == root.name)
    require(value["owner_sid"] == windows.current_sid() and value["repo"] == str(control.REPO))
    require(control.clock(value["created_at"]) <= control.clock(control.now()))
    require(value["data_dir"] == str(root / "data"))
    require(control._unlinked(Path(value["pg_bin"])).is_dir())
    ports = [value[key] for key in ("pg_port", "local_port", "public_port")]
    require(all(type(port) is int and 1024 <= port <= 65535 for port in ports))
    require(len(set(ports)) == 3)
    identity = control.closed(value["identity"], IDENTITY_KEYS)
    require(
        type(identity["database"]) is str
        and re.fullmatch(
            r"laicai_(?:monitor_[0-9]{8}|test_monitor_[0-9a-f]{12,32})", identity["database"]
        )
    )
    require(identity["owner"] in {"laicai_monitor_owner", "laicai_test_monitor_owner"})
    require(identity["marker"] == "laicai-monitor-profile:" + root.name)
    for key in ("oid", "owner_oid"):
        require(type(identity[key]) is int and 0 < identity[key] < 2**32)
    system = identity["system_identifier"]
    require(type(system) is str and re.fullmatch(r"[1-9][0-9]{0,19}", system))
    require(int(system) < 2**64)
    creation = control.closed(
        value["creation"],
        {
            "initdb_exit_code",
            "migration_exit_code",
            "schema_revision",
        },
    )
    require(all(type(creation[key]) is int for key in ("initdb_exit_code", "migration_exit_code")))
    require(creation["initdb_exit_code"] == creation["migration_exit_code"] == 0)
    require(creation["schema_revision"] in KNOWN_REVISIONS)
    return value, seal


def reject_pg_environment():
    require(not any(name.upper().startswith("PG") for name in os.environ))


def database_url(raw, bootstrap):
    from sqlalchemy.engine import make_url

    require(type(raw) is str and 0 < len(raw) <= 4096)
    url = make_url(raw)
    require(
        url.drivername == "postgresql+psycopg"
        and url.host == "127.0.0.1"
        and url.port == bootstrap["pg_port"]
        and url.username == bootstrap["identity"]["owner"]
        and url.database == bootstrap["identity"]["database"]
        and bool(url.password)
        and not url.query
    )
    return url


def inspect_database(raw, bootstrap, expected_revision=None):
    """Admission is actual RR/RO SQL against the original explicit local target."""
    import psycopg

    reject_pg_environment()
    expected_revision = REVISION if expected_revision is None else expected_revision
    require(expected_revision in KNOWN_REVISIONS)
    url = database_url(raw, bootstrap)
    with psycopg.connect(
        url.set(drivername="postgresql").render_as_string(hide_password=False),
        connect_timeout=3,
        options="-c statement_timeout=3000 -c lock_timeout=1000",
    ) as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        row = connection.execute("""SELECT current_database(),d.oid::bigint,
            pg_get_userbyid(d.datdba),d.datdba::bigint,shobj_description(d.oid,'pg_database'),
            (pg_control_system()).system_identifier::text,current_user,r.oid::bigint,
            current_setting('data_directory'),host(inet_server_addr()),inet_server_port()
            FROM pg_database d,pg_roles r WHERE d.datname=current_database()
            AND r.rolname=current_user""").fetchone()
        require(row is not None and len(row) == 11)
        actual = dict(
            zip(
                ("database", "oid", "owner", "owner_oid", "marker", "system_identifier"),
                row[:6],
                strict=True,
            )
        )
        require(actual == bootstrap["identity"])
        require(row[6:8] == (actual["owner"], actual["owner_oid"]))
        require(control._same_path(row[8], bootstrap["data_dir"]))
        require(row[9:] == ("127.0.0.1", bootstrap["pg_port"]))
        require(
            connection.execute("SELECT version_num FROM public.alembic_version").fetchall()
            == [(expected_revision,)]
        )
    return actual


def initialize(root, static_dir, *, local_port=8062, public_port=8060, pg_port=15434, relay=None):
    root = private_root(root)
    bootstrap, seal = read_bootstrap(root)
    require(bootstrap["creation"]["schema_revision"] == REVISION)
    require(
        [local_port, public_port, pg_port]
        == [bootstrap["local_port"], bootstrap["public_port"], bootstrap["pg_port"]]
    )
    require(not any((root / name).exists() for name in ("profile.json", "secret.json", "runs")))
    if relay is not None:
        admit_relay(relay, bootstrap)
    raw = os.environ.get("LAICAI_MONITOR_DATABASE_URL")
    database_url(raw, bootstrap)
    inspect_database(raw, bootstrap)
    from laicai.platform.runtime_identity import source_fingerprint

    profile = {
        "contract": PROFILE if relay is None else PROFILE_V2,
        "profile_id": root.name,
        "owner_sid": windows.current_sid(),
        "root": str(root),
        "bootstrap_sha256": seal,
        "static_dir": str(Path(static_dir)),
        "static_sha256": static_sha(static_dir),
        "source_sha256": source_fingerprint(),
        "python": str(Path(sys.executable).absolute()),
        "pg_files": pg_files(bootstrap),
        "created_at": control.now(),
        "public_origin": PAGES_ORIGIN,
    }
    if relay is not None:
        profile["relay"] = relay
    ciphertext = windows.protect(control.encode({"database_url": raw}))
    control._write(
        root / "secret.json",
        {
            "contract": "monitor-runtime-secret/v1",
            "ciphertext": base64.b64encode(ciphertext).decode(),
        },
    )
    control._write(root / "profile.json", profile)
    return profile


def load_profile(root, *, current=True):
    root = private_root(root)
    profile, seal = control._read(root / "profile.json")
    require(type(profile) is dict and profile.get("contract") in {PROFILE, PROFILE_V2})
    control.closed(
        profile, PROFILE_KEYS | ({"relay"} if profile["contract"] == PROFILE_V2 else set())
    )
    require(profile["profile_id"] == root.name)
    require(profile["owner_sid"] == windows.current_sid() and profile["root"] == str(root))
    require(profile["public_origin"] == PAGES_ORIGIN)
    bootstrap, bootstrap_seal = read_bootstrap(root)
    require(profile["bootstrap_sha256"] == bootstrap_seal)
    if profile["contract"] == PROFILE_V2:
        admit_relay(profile["relay"], bootstrap, current=current)
    if current:
        from laicai.platform.runtime_identity import source_fingerprint

        require(bootstrap["creation"]["schema_revision"] == REVISION)
        require(profile["source_sha256"] == source_fingerprint())
        require(control._same_path(profile["python"], sys.executable))
        require(profile["static_sha256"] == static_sha(profile["static_dir"]))
        require(profile["pg_files"] == pg_files(bootstrap))
    return root, profile, bootstrap, seal


def load_secret(root, bootstrap):
    value, _seal = control._read(root / "secret.json")
    control.closed(value, {"contract", "ciphertext"})
    require(value["contract"] == "monitor-runtime-secret/v1")
    plaintext = windows.unprotect(base64.b64decode(value["ciphertext"], validate=True))
    payload = control.decode(plaintext)
    control.closed(payload, {"database_url"})
    database_url(payload["database_url"], bootstrap)
    return payload["database_url"]


def task_xml(root, *, current=True):
    root, profile, _bootstrap, _seal = load_profile(root, current=current)
    name, sid = "\\LaicaiMonitor_" + root.name, profile["owner_sid"]
    task = ET.Element("Task", {"xmlns": windows.NS, "version": "1.2"})
    registration = ET.SubElement(task, "RegistrationInfo")
    for key, value in (
        ("Author", sid),
        ("URI", name),
        ("Description", "Laicai independent monitor " + root.name),
    ):
        ET.SubElement(registration, key).text = value
    trigger = ET.SubElement(ET.SubElement(task, "Triggers"), "LogonTrigger")
    ET.SubElement(trigger, "Enabled").text = "true"
    ET.SubElement(trigger, "UserId").text = sid
    principal = ET.SubElement(ET.SubElement(task, "Principals"), "Principal", {"id": "Monitor"})
    for key, value in (
        ("UserId", sid),
        ("LogonType", "InteractiveToken"),
        ("RunLevel", "LeastPrivilege"),
    ):
        ET.SubElement(principal, key).text = value
    settings = ET.SubElement(task, "Settings")
    for key, value in (windows._SETTINGS | {"Hidden": "true"}).items():
        ET.SubElement(settings, key).text = value
    idle = ET.SubElement(settings, "IdleSettings")
    ET.SubElement(idle, "StopOnIdleEnd").text = "false"
    ET.SubElement(idle, "RestartOnIdle").text = "false"
    action = ET.SubElement(ET.SubElement(task, "Actions", {"Context": "Monitor"}), "Exec")
    ET.SubElement(action, "Command").text = windows._path(profile["python"])
    ET.SubElement(action, "Arguments").text = subprocess.list2cmdline(
        ["-I", "-B", "-m", "laicai.market.monitor_runtime", "run", "--root", windows._path(root)]
    )
    ET.SubElement(action, "WorkingDirectory").text = windows._path(control.REPO)
    return ET.tostring(task, encoding="unicode")


def _task_trigger_sid(value):
    """Resolve only the real current user's SAM name; never adopt another account."""
    if type(value) is str and value.startswith("S-1-"):
        return windows._sid(value)
    require(os.name == "nt" and type(value) is str and 0 < len(value) <= 256)
    import ctypes
    from ctypes import wintypes as w

    security = ctypes.WinDLL("secur32", use_last_error=True)
    username = security.GetUserNameExW
    username.argtypes = [ctypes.c_int, w.LPWSTR, ctypes.POINTER(w.ULONG)]
    username.restype = ctypes.c_ubyte
    size = w.ULONG(512)
    name = ctypes.create_unicode_buffer(size.value)
    require(username(2, name, ctypes.byref(size)))  # NameSamCompatible, current Windows token.
    require(value.casefold() == name.value.casefold())
    native = ctypes.WinDLL("advapi32", use_last_error=True)
    lookup = native.LookupAccountNameW
    lookup.argtypes = [
        w.LPCWSTR,
        w.LPCWSTR,
        ctypes.c_void_p,
        ctypes.POINTER(w.DWORD),
        w.LPWSTR,
        ctypes.POINTER(w.DWORD),
        ctypes.POINTER(w.DWORD),
    ]
    lookup.restype = w.BOOL
    length, domain_length, kind = w.DWORD(), w.DWORD(), w.DWORD()
    require(
        not lookup(
            None,
            value,
            None,
            ctypes.byref(length),
            None,
            ctypes.byref(domain_length),
            ctypes.byref(kind),
        )
    )
    require(ctypes.get_last_error() == 122 and 8 <= length.value <= 68)
    require(0 < domain_length.value <= 256)
    sid = ctypes.create_string_buffer(length.value)
    domain = ctypes.create_unicode_buffer(domain_length.value)
    require(
        lookup(
            None,
            value,
            sid,
            ctypes.byref(length),
            domain,
            ctypes.byref(domain_length),
            ctypes.byref(kind),
        )
    )
    require(kind.value == 1)  # SidTypeUser, never a group principal.
    from laicai.platform.local_backup_files import _windows

    result = windows._sid(_windows().sid_text(sid))
    require(result == windows.current_sid())
    return result


def matching_task(actual, expected):
    """Compare the whole task; only documented scheduler defaults are normalized."""
    try:

        def normalized(xml):
            require(type(xml) is str and len(xml.encode()) <= windows.MAX_XML and "<!" not in xml)
            node = ET.fromstring(xml)
            require(node.tag == "{" + windows.NS + "}Task")
            ns = "{" + windows.NS + "}"
            require(node.attrib.get("version") in {"1.2", "1.3", "1.4"})
            node.attrib["version"] = "1.2"
            registration = node.find(ns + "RegistrationInfo")
            if registration is not None:
                for child in list(registration):
                    if child.tag == ns + "Date":
                        require(type(child.text) is str and 0 < len(child.text) <= 40)
                        datetime.fromisoformat(child.text)
                        registration.remove(child)
            principal = node.find(ns + "Principals/" + ns + "Principal")
            if principal is not None and principal.find(ns + "RunLevel") is None:
                ET.SubElement(principal, ns + "RunLevel").text = "LeastPrivilege"
            settings = node.find(ns + "Settings")
            if settings is not None:
                # These documented defaults are also used by the existing
                # backup-task parser. Nondefault drain/security settings still
                # have to be present and match exactly.
                for key, value in windows._DEFAULTS.items():
                    if settings.find(ns + key) is None:
                        ET.SubElement(settings, ns + key).text = value
            trigger = node.find(ns + "Triggers/" + ns + "LogonTrigger")
            if trigger is not None:
                if trigger.find(ns + "Enabled") is None:
                    ET.SubElement(trigger, ns + "Enabled").text = "true"
                user = trigger.find(ns + "UserId")
                require(user is not None)
                user.text = _task_trigger_sid(user.text)

            def shape(item):
                return (
                    item.tag,
                    tuple(sorted(item.attrib.items())),
                    (item.text or "").strip(),
                    tuple(sorted(shape(child) for child in item)),
                )

            return shape(node)

        return normalized(actual) == normalized(expected)
    except Exception:
        return False


def disabled_task_xml(xml):
    """Construct the sole permitted retirement change, never a new runnable task."""
    require(type(xml) is str and len(xml.encode()) <= windows.MAX_XML and "<!" not in xml)
    node = ET.fromstring(xml)
    ns = "{" + windows.NS + "}"
    require(node.tag == ns + "Task")
    settings = node.findall(ns + "Settings")
    require(len(settings) == 1)
    enabled = settings[0].findall(ns + "Enabled")
    require(len(enabled) <= 1)
    if enabled:
        require((enabled[0].text or "").strip() == "true")
        enabled[0].text = "false"
    else:
        ET.SubElement(settings[0], ns + "Enabled").text = "false"
    return ET.tostring(node, encoding="unicode")


def only_task_disabled(actual, before):
    """Whole XML equality apart from Enabled and insignificant XML formatting."""
    try:
        expected = disabled_task_xml(before)

        def shape(xml):
            require(type(xml) is str and len(xml.encode()) <= windows.MAX_XML and "<!" not in xml)

            def item(node):
                return (
                    node.tag,
                    tuple(sorted(node.attrib.items())),
                    (node.text or "").strip(),
                    tuple(sorted(item(child) for child in node)),
                )

            return item(ET.fromstring(xml))

        return shape(actual) == shape(expected)
    except Exception:
        return False


class _Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise RuntimeRejected()


def arguments(argv):
    parser = _Parser(allow_abbrev=False)
    commands = parser.add_subparsers(dest="operation", required=True, parser_class=_Parser)
    for operation in (
        "init",
        "run",
        "host",
        "stop",
        "task-xml",
        "status",
        "diagnose",
        "retire-check",
    ):
        command = commands.add_parser(operation, allow_abbrev=False)
        command.add_argument("--root", required=True)
        if operation == "init":
            command.add_argument("--static-dir", required=True)
            command.add_argument("--local-port", type=int, default=8062)
            command.add_argument("--public-port", type=int, default=8060)
            command.add_argument("--pg-port", type=int, default=15434)
            command.add_argument("--relay-config")
        elif operation == "task-xml":
            command.add_argument("--original-profile", action="store_true")
        elif operation == "host":
            command.add_argument("--deployment", required=True)
            command.add_argument("--supervision", required=True)
            command.add_argument("--generation", required=True)
    return parser.parse_args(argv)


def main(argv=None):
    from laicai.platform.safe_logging import configure_safe_logging

    configure_safe_logging()
    args = arguments(argv)
    if args.operation == "init":
        require(args.static_dir is not None)
        initialize(
            args.root,
            args.static_dir,
            local_port=args.local_port,
            public_port=args.public_port,
            pg_port=args.pg_port,
            relay=control._read(Path(args.relay_config))[0] if args.relay_config else None,
        )
        result = {"status": "profile_initialized", "profile_id": Path(args.root).name}
    elif args.operation == "task-xml":
        print(task_xml(args.root, current=not args.original_profile), flush=True)
        return 0
    elif args.operation in {"status", "diagnose", "retire-check"}:
        from laicai.market.monitor_runtime_host import diagnose, retire_admission

        result = (
            retire_admission(args.root) if args.operation == "retire-check" else diagnose(args.root)
        )
        print(json.dumps(result), flush=True)
        return 0
    else:
        from laicai.market.monitor_runtime_host import run, stop

        if args.operation == "host":
            result = run(
                args.root,
                deployment_id=args.deployment,
                supervision_id=args.supervision,
                generation_id=args.generation,
            )
        elif args.operation == "run":
            result = run(args.root)
        elif (Path(args.root) / "supervisor-active.json").exists():
            from laicai.market.monitor_supervisor import stop as stop_supervisor

            result = stop_supervisor(args.root)
        else:
            result = stop(args.root)
    print(json.dumps(result), flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        print('{"status":"unconfirmed","code":"MONITOR_RUNTIME_UNCONFIRMED"}', file=sys.stderr)
        raise SystemExit(3) from None
    except KeyboardInterrupt:
        print('{"status":"unconfirmed","code":"MONITOR_RUNTIME_INTERRUPTED"}', file=sys.stderr)
        raise SystemExit(130) from None
