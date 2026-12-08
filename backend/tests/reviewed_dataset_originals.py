"""Read one pinned historical archive; replay only its admitted market inputs.

This is a TEST acceptance helper, not a source collector or an SQL restore tool.
Archive SQL is decoded as data and is never executed. A replay creates a current
backfill observation while retaining the original source/calendar receipt clocks.
"""

import copy
import hashlib
import json
import re
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.market.capabilities import research_disabled
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    SnapshotBar,
    StrategyVersion,
)
from laicai.research import pipeline
from laicai.research.backtests import baostock_dataset as adapter

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = "artifacts/t14-real-backtest-20261011.dump"
ARCHIVE_BYTES = 323357
ARCHIVE_SHA256 = "6bb52a66f560d34a9fe0d150b19f31f39376f12a232b436f6c9c7473972e4b35"
COPY_DATA_SHA256 = "af14e72510f1ba0d37e2c7d8a23d05ef2c1952bd431c5bbe1e3fa7ecd4d44760"
SNAPSHOT_ID = "f121206e9ef2fbb0bbf87fe25737ec3ca9ff0960d33adc715bf0c64a2c744e71"
OBSERVATION_ID = "929f2d2043a143dde7641e7c3d3ed64e29d12e317257c9a13a8c00c5de654c9f"
HEAD = "0046_forward_simulation"
CAP = 1024 * 1024
MODELS = (
    Instrument,
    StrategyVersion,
    CalendarSnapshot,
    BarRevision,
    DataSnapshot,
    SnapshotBar,
    Observation,
)
COLUMNS = {
    model.__tablename__: tuple(column.name for column in model.__table__.columns)
    for model in MODELS
}
COUNTS = dict(zip(COLUMNS, (1, 4, 1, 183, 1, 183, 1), strict=True))
IDENTITY = ("database", "oid", "owner", "owner_oid", "marker", "system_identifier")
EMPTY = tuple(COLUMNS)[1:] + (
    "backtest_datasets",
    "backtest_runs",
    "backtest_reports",
    "research_runs",
    "strategy_releases",
    "simulation_accounts",
    "simulation_facts",
    "procrastinate_jobs",
)
GATES = (
    "market_collection_enabled",
    "fund_distributions_enabled",
    "fund_profiles_enabled",
    "fund_cash_sources_enabled",
    "stock_profiles_enabled",
    "stock_daily_display_enabled",
    "incident_monitor_enabled",
    "stock_cash_evidence_enabled",
    "auth_enabled",
)
PREAMBLE = {
    "SET statement_timeout = 0;",
    "SET lock_timeout = 0;",
    "SET idle_in_transaction_session_timeout = 0;",
    "SET transaction_timeout = 0;",
    "SET client_encoding = 'UTF8';",
    "SET standard_conforming_strings = on;",
    "SELECT pg_catalog.set_config('search_path', '', false);",
    "SET check_function_bodies = false;",
    "SET xmloption = content;",
    "SET client_min_messages = warning;",
    "SET row_security = off;",
}


class OriginalsRejected(ValueError):
    def __init__(self):
        self.code = "REVIEWED_DATASET_ORIGINALS_INVALID"
        super().__init__(self.code)


def require(value):
    if not value:
        raise OriginalsRejected()


def sha(value):
    return hashlib.sha256(value).hexdigest()


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode()


def strict_json(value):
    def pairs(items):
        result = {}
        for key, item in items:
            require(key not in result)
            result[key] = item
        return result

    def invalid(_value):
        raise OriginalsRejected()

    return json.loads(value, object_pairs_hook=pairs, parse_float=invalid, parse_constant=invalid)


def copy_value(value):
    """Decode PostgreSQL COPY text escapes, without interpreting SQL."""
    if value == r"\N":
        return None
    require(type(value) is str and "\x00" not in value)
    mapping = {
        ord(key): item
        for key, item in {"b": 8, "f": 12, "n": 10, "r": 13, "t": 9, "v": 11, "\\": 92}.items()
    }
    original, decoded, index = value.encode("utf-8"), bytearray(), 0
    while index < len(original):
        item = original[index]
        index += 1
        if item != 92:
            decoded.append(item)
            continue
        require(index < len(original))
        item = original[index]
        index += 1
        if item in mapping:
            decoded.append(mapping[item])
        elif 48 <= item <= 55:
            token = bytes((item,))
            while len(token) < 3 and index < len(original) and 48 <= original[index] <= 55:
                token += bytes((original[index],))
                index += 1
            number = int(token, 8)
            require(number <= 255)
            decoded.append(number)
        elif item == 120:
            token = b""
            while (
                len(token) < 2
                and index < len(original)
                and chr(original[index]) in "0123456789abcdefABCDEF"
            ):
                token += bytes((original[index],))
                index += 1
            require(bool(token))
            decoded.append(int(token, 16))
        else:
            raise OriginalsRejected()
    result = decoded.decode("utf-8", errors="strict")
    require("\x00" not in result)
    return result


def decode_copies(body):
    require(type(body) is bytes and 0 < len(body) <= CAP)
    value = body.decode("utf-8", errors="strict")
    require("\x00" not in value)
    blocks, current, restriction = {}, None, None
    for line in value.splitlines():
        if not line or line.startswith("--"):
            require(current is None or not line)
            continue
        if current is not None:
            if line == r"\.":
                current = None
            else:
                require(len(line.split("\t")) == len(blocks[current]["columns"]))
                blocks[current]["rows"].append(line)
                require(len(blocks[current]["rows"]) <= 5000)
            continue
        match = re.fullmatch(r"COPY public\.([a-z_]+) \(([^)]+)\) FROM stdin;", line)
        if match:
            name = match[1]
            columns = tuple(item.strip('"') for item in match[2].split(", "))
            require(name in COLUMNS and name not in blocks and columns == COLUMNS[name])
            require(
                match[2]
                == ", ".join('"position"' if item == "position" else item for item in COLUMNS[name])
            )
            blocks[name] = {"columns": list(columns), "rows": []}
            current = name
        elif line.startswith("\\restrict "):
            require(restriction is None and re.fullmatch(r"\\restrict [A-Za-z0-9]{32,128}", line))
            restriction = line.split()[1]
        elif line.startswith("\\unrestrict "):
            require(restriction is not None and line == "\\unrestrict " + restriction)
        else:
            require(line in PREAMBLE)
    require(current is None and set(blocks) == set(COLUMNS))
    for block in blocks.values():
        block["rows"].sort()
    return blocks


def typed_rows(blocks):
    rows = {}
    for model in MODELS:
        name = model.__tablename__
        require(len(blocks[name]["rows"]) == COUNTS[name])
        rows[name] = []
        for raw in blocks[name]["rows"]:
            row = {}
            for column, item in zip(model.__table__.columns, raw.split("\t"), strict=True):
                value = copy_value(item)
                require(value is not None or column.nullable)
                if value is not None:
                    kind = column.type.python_type
                    if kind is dict:
                        value = strict_json(value)
                        require(type(value) in (dict, list))
                    elif kind is datetime:
                        value = datetime.fromisoformat(value)
                        require(value.utcoffset() is not None)
                        value = value.astimezone(UTC)
                    elif kind is bool:
                        require(value in ("t", "f"))
                        value = value == "t"
                    elif kind is int:
                        require(re.fullmatch(r"0|[1-9][0-9]{0,18}", value))
                        value = int(value)
                    elif kind is Decimal:
                        require(re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]{1,20})?", value))
                        value = Decimal(value)
                    elif kind is not str:
                        value = kind.fromisoformat(value)
                row[column.name] = value
            rows[name].append(row)
    return rows


def admitted_batch(body):
    blocks = decode_copies(body)
    require(sha(canonical(blocks)) == COPY_DATA_SHA256)
    rows = typed_rows(blocks)
    instrument = rows["instruments"][0]
    require(
        tuple(
            instrument[key]
            for key in (
                "id",
                "symbol",
                "venue",
                "asset_type",
                "currency",
                "timezone",
                "verification_status",
            )
        )
        == ("XSHG:510300", "510300", "XSHG", "etf", "CNY", "Asia/Shanghai", "verified")
    )
    require(not research_disabled(Instrument(**instrument)))
    require(instrument["capabilities"]["simulation"]["status"] == "disabled")
    versions = [item for item in rows["strategy_versions"] if item["id"] == pipeline.STRATEGY_ID]
    require(len(versions) == 1 and versions[0]["code_hash"] == pipeline.STRATEGY_CODE_HASH)
    require(versions[0]["parameters"] == pipeline.STRATEGY_PARAMETERS)
    snapshot, observation = rows["data_snapshots"][0], rows["observations"][0]
    require(snapshot["id"] == SNAPSHOT_ID and observation["id"] == OBSERVATION_ID)
    require(
        observation["snapshot_id"] == SNAPSHOT_ID
        and observation["input_hash"] == snapshot["input_hash"]
    )
    require(observation["kind"] == "initialization" and observation["sequence"] == 1)
    require(observation["observed_at"] >= snapshot["cutoff"])
    bars = {item["id"]: item for item in rows["bar_revisions"]}
    members = sorted(rows["snapshot_bars"], key=lambda item: item["position"])
    require(len(bars) == 183 and [item["position"] for item in members] == list(range(183)))
    require(all(item["snapshot_id"] == SNAPSHOT_ID for item in members))
    ordered = [bars[item["bar_id"]] for item in members]
    source = pipeline.SourceEvidence.model_validate(ordered[0]["source_evidence"])
    calendar_row = rows["calendar_snapshots"][0]
    calendar = pipeline.CalendarInput.model_validate(
        {**calendar_row["evidence"], "sessions": calendar_row["sessions"]}
    )
    require(calendar_row["id"] == snapshot["calendar_id"])
    require(
        calendar.as_of == calendar_row["as_of"]
        and calendar.verified is calendar_row["verified"] is True
    )
    batch = pipeline.ObservationBatch(
        instrument_id=instrument["id"],
        data_mode="real",
        decision_date=snapshot["decision_date"],
        cutoff=snapshot["cutoff"],
        kind="backfill",
        source=source,
        calendar=calendar,
        bars=tuple(
            pipeline.BarInput(
                **{key: row[key] for key in pipeline.BarInput.model_fields if key != "is_complete"}
            )
            for row in ordered
        ),
    )
    prepared = pipeline.prepare_batch(batch)
    require(prepared.calendar_hash == calendar_row["id"])
    require(
        [
            pipeline.digest({"instrument": batch.instrument_id, "bar": item})
            for item in prepared.bar_hashes
        ]
        == [item["id"] for item in ordered]
    )
    for row in ordered:
        adapter._source_bar(BarRevision(**row), batch.cutoff)
        require(row["source_evidence"] == ordered[0]["source_evidence"])
    expected = pipeline.digest(
        {
            "bars": [item["id"] for item in ordered],
            "calendar": prepared.calendar_hash,
            "strategy": pipeline.STRATEGY_ID,
            "strategy_code": pipeline.STRATEGY_CODE_HASH,
            "decision_date": batch.decision_date.isoformat(),
        }
    )
    require(expected == snapshot["input_hash"])
    require(
        pipeline.digest({"input_hash": expected, "cutoff": pipeline.utc_string(batch.cutoff)})
        == SNAPSHOT_ID
    )
    return batch, instrument


@dataclass(frozen=True)
class Originals:
    archive_bytes: int
    archive_sha256: str
    copy_stdout: bytes
    batch: pipeline.ObservationBatch

    def descriptor(self):
        return {
            "archive": ARCHIVE,
            "archive_bytes": self.archive_bytes,
            "archive_sha256": self.archive_sha256,
            "copy_stdout_bytes": len(self.copy_stdout),
            "copy_stdout_sha256": sha(self.copy_stdout),
            "copy_data_sha256": COPY_DATA_SHA256,
            "original_snapshot_id": SNAPSHOT_ID,
            "original_observation_id": OBSERVATION_ID,
            "bar_count": len(self.batch.bars),
        }


def _closed_model(value):
    if isinstance(value, BaseModel):
        require(
            set(vars(value)) == set(type(value).model_fields) and value.__pydantic_extra__ is None
        )
        for child in vars(value).values():
            _closed_model(child)
    elif isinstance(value, (list, tuple)):
        for child in value:
            _closed_model(child)


def validate_originals(value):
    require(
        type(value) is Originals
        and value.archive_bytes == ARCHIVE_BYTES
        and value.archive_sha256 == ARCHIVE_SHA256
    )
    _closed_model(value.batch)
    batch, _instrument = admitted_batch(value.copy_stdout)
    require(
        type(value.batch) is pipeline.ObservationBatch
        and value.batch.model_dump(mode="json") == batch.model_dump(mode="json")
    )
    return Originals(ARCHIVE_BYTES, ARCHIVE_SHA256, value.copy_stdout, batch)


def load_originals(repo_root=ROOT):
    root = Path(repo_root).resolve()
    require(root == ROOT and not Path(repo_root).is_symlink())
    archive = root / ARCHIVE
    require(archive.is_file() and not archive.is_symlink() and not archive.is_junction())
    before = archive.stat()
    require(before.st_size == ARCHIVE_BYTES and before.st_nlink == 1)
    raw = archive.read_bytes()
    after = archive.stat()
    require(
        (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
        == (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
    )
    require(len(raw) == ARCHIVE_BYTES and sha(raw) == ARCHIVE_SHA256)
    arguments = [
        str(root / ".tools/postgresql-17.11/pgsql/bin/pg_restore.exe"),
        "--data-only",
        "--no-owner",
        "--no-privileges",
        "--file=-",
    ]
    for table in COLUMNS:
        arguments.extend(("--table", table))
    arguments.append(str(archive))
    result = subprocess.run(arguments, capture_output=True, timeout=15, check=False)
    require(result.returncode == 0 and result.stderr == b"")
    finished = archive.stat()
    require(
        (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
        == (finished.st_dev, finished.st_ino, finished.st_size, finished.st_mtime_ns)
        and archive.read_bytes() == raw
    )
    batch, _instrument = admitted_batch(result.stdout)
    return validate_originals(Originals(ARCHIVE_BYTES, ARCHIVE_SHA256, result.stdout, batch))


def seed_original_market(owned, originals):
    """Root-only normal publication into a new owned TEST; never adopt old facts."""
    originals = validate_originals(originals)
    require(getattr(owned, "outcome_unconfirmed", None) is True)
    require(all(getattr(owned.settings, name) is False for name in GATES))
    url = owned.engine.url
    require(
        (url.drivername, url.host, url.port, url.username)
        == ("postgresql+psycopg", "127.0.0.1", 15432, "laicai")
        and url.password
        and not url.query
    )
    require(
        url.database == owned.identity["database"] and "test" in url.database.lower().split("_")
    )
    require(
        set(owned.identity) == set(IDENTITY)
        and re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", owned.identity["marker"])
    )
    require(owned.settings.require_database_url() == url.render_as_string(hide_password=False))
    batch, instrument = admitted_batch(originals.copy_stdout)
    new_run_id = str(uuid4())
    observed_at = datetime.now(UTC)
    with Session(owned.engine) as session, session.begin():
        actual = session.execute(
            text(
                "SELECT current_database(),d.oid,current_user,d.datdba,"
                "shobj_description(d.oid,'pg_database'),"
                "(pg_control_system()).system_identifier::text FROM pg_database d "
                "WHERE d.datname=current_database()"
            )
        ).one()
        require(dict(zip(IDENTITY, actual, strict=True)) == owned.identity)
        require(
            session.execute(text("SELECT host(inet_server_addr()),inet_server_port()")).one()
            == ("127.0.0.1", 15432)
        )
        require(session.scalars(text("SELECT version_num FROM alembic_version")).all() == [HEAD])
        for table in EMPTY:
            require(session.scalar(text(f'SELECT count(*) FROM public."{table}"')) == 0)
        require(
            session.execute(
                text("SELECT last_value,is_called FROM observations_sequence_seq")
            ).one()
            == (1, False)
        )
        identity = session.scalar(
            select(Instrument).where(Instrument.id == batch.instrument_id).with_for_update()
        )
        require(identity is not None and not research_disabled(identity))
        require(
            all(
                getattr(identity, key) == instrument[key]
                for key in ("id", "symbol", "venue", "asset_type", "currency", "timezone")
            )
        )
        if identity.verification_status == "verified":
            require(all(getattr(identity, key) == item for key, item in instrument.items()))
        else:
            require(
                identity.verification_status == "unverified"
                and identity.capabilities["simulation"]["status"] == "disabled"
            )
            identity.name = instrument["name"]
            identity.verification_status = "verified"
            identity.capabilities = copy.deepcopy(instrument["capabilities"])
        session.flush()
        publication = pipeline.commit_observation(
            session,
            pipeline.prepare_batch(batch),
            run_id=new_run_id,
            attempt=1,
            observed_at=observed_at,
        )
        require(
            publication.snapshot_id == SNAPSHOT_ID
            and publication.kind == "backfill"
            and publication.reused is False
        )
        stored = session.get(Observation, publication.observation_id)
        require(
            stored.kind == "backfill" and stored.sequence == 1 and stored.observed_at == observed_at
        )
        require(stored.id != OBSERVATION_ID and stored.run_id == new_run_id)
    return {
        **originals.descriptor(),
        "new_observation_id": publication.observation_id,
        "new_run_id": new_run_id,
        "new_observed_at": observed_at.isoformat(),
        "kind": "backfill",
        "snapshot_id": publication.snapshot_id,
        "view_context_id": f"v1:{SNAPSHOT_ID}:none:1",
    }
