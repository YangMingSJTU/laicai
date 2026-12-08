"""Independent append-only SQLite file. No legacy engine, source, or migrations."""

import base64
import hashlib
import os
import sqlite3
import stat
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from laicai.market.opportunities_contract import canonical, decode

APPLICATION_ID = 0x4C434F50
MAX_STORE_BYTES = 256 * 1024 * 1024
DDL = """
CREATE TABLE meta(id INTEGER PRIMARY KEY CHECK(id=1),test INTEGER NOT NULL CHECK(test IN(0,1)));
CREATE TABLE reviews(id TEXT PRIMARY KEY,source_id TEXT NOT NULL,
 payload TEXT NOT NULL,sha256 TEXT NOT NULL);
CREATE TABLE analyses(seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT UNIQUE NOT NULL,
 request_id TEXT UNIQUE NOT NULL,request_hash TEXT NOT NULL,
 payload TEXT NOT NULL,sha256 TEXT NOT NULL);
CREATE TABLE observations(seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT UNIQUE NOT NULL,
 analysis_id TEXT NOT NULL REFERENCES analyses(id),payload TEXT NOT NULL,sha256 TEXT NOT NULL);
CREATE INDEX observation_analysis ON observations(analysis_id,seq);
"""
for _table in ("meta", "reviews", "analyses", "observations"):
    for _action in ("UPDATE", "DELETE"):
        DDL += (
            f"CREATE TRIGGER protect_{_table}_{_action.lower()} BEFORE {_action} ON {_table} "
            "BEGIN SELECT RAISE(ABORT,'opportunities history is immutable'); END;\n"
        )


def regular(path):
    path = Path(path).absolute()
    for part in (path, *path.parents):
        if part.is_symlink() or getattr(part, "is_junction", lambda: False)():
            raise ValueError("Linked opportunity store rejected")
    if path.is_file():
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_STORE_BYTES:
            raise ValueError("Store file invalid or capacity exceeded")
    return path


def path(root):
    return regular(regular(root) / "opportunities.sqlite3")


def initialize(root, *, test=False):
    root = regular(root)
    root.mkdir(parents=True, exist_ok=True)
    if any((root / name).exists() for name in ("bootstrap.json", "profile.json", "PG_VERSION")):
        raise ValueError("Use a separate opportunity-store directory")
    target = path(root)
    descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(descriptor)
    with sqlite3.connect(target) as conn:
        conn.executescript(DDL)
        conn.execute(f"PRAGMA application_id={APPLICATION_ID}")
        conn.execute("PRAGMA user_version=1")
        conn.execute("INSERT INTO meta VALUES(1,?)", (int(test),))
    return target


def connect(root, *, write=False):
    target = path(root)
    if not target.is_file():
        raise ValueError("Store has not been initialized")
    uri = "file:" + quote(target.as_posix(), safe="/:") + ("?mode=rw" if write else "?mode=ro")
    conn = sqlite3.connect(uri, uri=True, timeout=1, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA trusted_schema=OFF")
        conn.execute("PRAGMA foreign_keys=ON")
        if not write:
            conn.execute("PRAGMA query_only=ON")
        if (
            conn.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID
            or conn.execute("PRAGMA user_version").fetchone()[0] != 1
        ):
            raise ValueError("Wrong store format")
        if catalog(conn) != expected_catalog():
            raise ValueError("Store schema or protections differ")
        meta = conn.execute("SELECT id,test FROM meta").fetchall()
        if len(meta) != 1 or tuple(meta[0]) not in {(1, 0), (1, 1)}:
            raise ValueError("Store mode invalid")
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        return conn
    except BaseException:
        conn.close()
        raise


def catalog(conn):
    return tuple(
        tuple(x)
        for x in conn.execute(
            "SELECT type,name,tbl_name,sql FROM sqlite_master "
            "WHERE name NOT LIKE 'sqlite_%' ORDER BY type,name"
        )
    )


@lru_cache(maxsize=1)
def expected_catalog():
    # Only the immutable schema template is cached, never user facts or admission.
    with sqlite3.connect(":memory:") as conn:
        conn.executescript(DDL)
        return catalog(conn)


def sealed(row):
    raw = row["payload"].encode("utf-8")
    if hashlib.sha256(raw).hexdigest() != row["sha256"]:
        raise ValueError("Stored document hash mismatch")
    value = decode(raw)
    if canonical(value) != row["payload"]:
        raise ValueError("Stored document encoding differs")
    return value


def insert(conn, table, values):
    if table not in {"reviews", "analyses", "observations"}:
        raise ValueError("Unknown store table")
    payload = canonical(values.pop("payload"))
    values = values | {
        "payload": payload,
        "sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
    }
    keys = tuple(values)
    conn.execute(
        f"INSERT INTO {table}({','.join(keys)}) VALUES({','.join('?' for _ in keys)})",
        tuple(values[k] for k in keys),
    )


def encode_original(raw):
    return {
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "base64": base64.b64encode(raw).decode("ascii"),
    }


def original(value):
    if set(value) != {"bytes", "sha256", "base64"}:
        raise ValueError("Original bytes seal invalid")
    raw = base64.b64decode(value["base64"], validate=True)
    if len(raw) != value["bytes"] or hashlib.sha256(raw).hexdigest() != value["sha256"]:
        raise ValueError("Original bytes altered")
    return raw
