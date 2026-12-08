"""Opt-in, original-store backup/migration runner. Import performs no IO."""

import hashlib
import subprocess
import sys
import time
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from laicai.market import monitor_deployment as deployment
from laicai.market import monitor_runtime as profile
from laicai.market import monitor_runtime_host as host
from laicai.market import monitor_schema_deployment as schema
from laicai.market import monitor_static_deployment as static
from laicai.market.monitor_windows import StoreLease
from laicai.platform import local_control as control

_RETAINED = []


def snapshot(raw, bootstrap, revision, directory, phase):
    import psycopg
    from psycopg import sql

    profile.require(profile.inspect_database(raw, bootstrap, revision) == bootstrap["identity"])
    url = profile.database_url(raw, bootstrap)
    tables, sequences, total = {}, {}, 0
    with psycopg.connect(
        url.set(drivername="postgresql").render_as_string(hide_password=False),
        connect_timeout=3,
        options="-c statement_timeout=3000 -c lock_timeout=1000",
    ) as connection:
        connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        connection.execute("SET LOCAL TIME ZONE 'UTC'")
        profile.require(
            connection.execute("SELECT version_num FROM public.alembic_version").fetchall()
            == [(revision,)]
        )
        names = connection.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
        ).fetchall()
        profile.require(len(names) == 79)
        for (name,) in names:
            digest, count = hashlib.sha256(), 0
            projection = (
                sql.SQL("(to_jsonb(t) - 'clock_policy')::text")
                if name == "intraday_quotes"
                else sql.SQL("to_jsonb(t)::text")
            )
            query = sql.SQL("SELECT {} FROM public.{} t ORDER BY 1").format(
                projection, sql.Identifier(name)
            )
            with connection.cursor() as cursor:
                cursor.execute(query)
                for row in cursor:
                    encoded = row[0].encode("utf-8")
                    total += len(encoded)
                    profile.require(total <= 64 * 1024 * 1024 and count < 200000)
                    digest.update(len(encoded).to_bytes(8, "big"))
                    digest.update(encoded)
                    count += 1
            tables[name] = {"rows": count, "sha256": digest.hexdigest()}
        if revision == schema.TO:
            profile.require(
                connection.execute(
                    "SELECT count(*) FROM public.intraday_quotes WHERE clock_policy IS NOT NULL"
                ).fetchone()
                == (0,)
            )
        names = connection.execute(
            "SELECT sequencename FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename"
        ).fetchall()
        profile.require(len(names) == 15)
        for (name,) in names:
            row = connection.execute(
                sql.SQL("SELECT last_value,is_called FROM public.{}").format(sql.Identifier(name))
            ).fetchone()
            sequences[name] = {"last_value": row[0], "is_called": row[1]}
        columns = connection.execute("""SELECT attname,format_type(atttypid,atttypmod),attnotnull
            FROM pg_attribute WHERE attrelid='public.intraday_quotes'::regclass
            AND attnum>0 AND NOT attisdropped ORDER BY attnum""").fetchall()
        constraints = connection.execute("""SELECT conname,pg_get_constraintdef(oid),convalidated
            FROM pg_constraint WHERE conrelid='public.intraday_quotes'::regclass
            ORDER BY conname""").fetchall()
        profile.require(all(row[2] is True for row in constraints))
        triggers = connection.execute("""SELECT c.relname||'.'||t.tgname,pg_get_triggerdef(t.oid)
            FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
            JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY 1""").fetchall()
        definitions = {
            "quote_columns": [
                {"name": row[0], "type": row[1], "not_null": row[2]} for row in columns
            ],
            "quote_constraints": {row[0]: row[1] for row in constraints},
            "triggers": dict(triggers),
        }
        schema_sha = control._write(directory / (phase + "-schema.json"), definitions)
    return {
        "contract": schema.SNAPSHOT,
        "identity": deepcopy(bootstrap["identity"]),
        "data_dir": bootstrap["data_dir"],
        "schema_revision": revision,
        "tables": tables,
        "sequences": sequences,
        "schema_sha256": schema_sha,
    }


def _process(args, directory, label, environment, *, stdout=None):
    """No exception or credential text is retained from external tools."""
    with (directory / (label + ".stdout")).open("xb") as stream:
        child = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=stream if stdout is None else stdout,
            stderr=subprocess.DEVNULL,
            env=environment,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        native = None
        try:
            native = control.NativeProcess(child.pid)
            profile.require(native.identity["parent_pid"] == __import__("os").getpid())
            exit_code = child.wait()
            profile.require(native.exit_code() == exit_code == 0)
            identity = deepcopy(native.identity)
            native.close()
            profile.require(native.cleanup_confirmed is True)
            result = {
                "pid": child.pid,
                "exit_code": exit_code,
                "native": identity,
                "handles_closed": True,
            }
            control._write(directory / (label + ".result.json"), result)
            return result
        except BaseException:
            # No Kill or retry. Preserve an unknown child and its original handle.
            _RETAINED.append((child, native))
            raise


def migrate(root, predecessor_id, predecessor_seal, *, review_id, review_seal):
    """Only explicit CLI --run calls this; never runs a source or Task."""
    host.admit_environment()
    previous = schema._previous(
        root, {"deployment_id": predecessor_id, "deployment_sha256": predecessor_seal}
    )
    review_ref = {"review_id": review_id, "review_sha256": review_seal}
    static._review(previous, review_ref)
    with StoreLease(previous.root):
        # Reuse original seven-process normal STOP and cadence admission.
        provisional = deepcopy(previous)
        object.__setattr__(
            provisional,
            "deployment_document",
            previous.deployment_document
            | {"predecessor": static._reference(previous), "admission": {"review": review_ref}},
        )
        static.normal_predecessor(provisional)
        bootstrap = previous.bootstrap
        ports = deployment._ports(bootstrap, previous.effective_document["relay"])
        profile.require(not any(control._listeners(port) for port in ports))
        profile.require(not (Path(bootstrap["data_dir"]) / "postmaster.pid").exists())
        profile.require(profile.pg_files(bootstrap) == previous.effective_document["pg_files"])
        host.verify_offline(bootstrap)
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        from laicai.platform.runtime_identity import source_fingerprint

        profile.require(profile.REVISION == schema.TO)
        profile.require(
            ScriptDirectory.from_config(
                Config(str(control.REPO / "backend/alembic.ini"))
            ).get_heads()
            == [schema.TO]
        )
        source_sha = source_fingerprint()
        migration_sha = profile.file_sha(
            control.REPO / "backend/migrations/versions" / schema.MIGRATION_FILE
        )
        raw = profile.load_secret(previous.root, bootstrap)
        url = profile.database_url(raw, bootstrap)
        parent = control._private(
            previous.root / "schema-migrations",
            create=not (previous.root / "schema-migrations").exists(),
        )
        directory = control._private(parent / uuid4().hex, create=True)
        started = control.now()
        control._write(
            directory / "intent.json",
            {
                "contract": "monitor-schema-migration-intent/v1",
                "status": "outcome_unconfirmed",
                "predecessor": static._reference(previous),
                "review": review_ref,
                "from_revision": schema.FROM,
                "to_revision": schema.TO,
                "source_sha256": source_sha,
                "created_at": started,
            },
        )
        pg = native = None
        owned, stopping = False, False
        try:
            with (directory / "postgres.log").open("xb") as stream:
                pg = subprocess.Popen(
                    host.pg_command(bootstrap, "start"),
                    stdin=subprocess.DEVNULL,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    env=host.child_environment(),
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            native = control.NativeProcess(pg.pid)
            profile.require(native.identity["parent_pid"] == __import__("os").getpid())
            profile.require(
                control._same_path(
                    native.identity["image"], Path(bootstrap["pg_bin"]) / "postgres.exe"
                )
            )
            profile.require(native.exit_code() == 259)
            owned = True
            deadline = time.monotonic() + 30
            while True:
                profile.require(native.exit_code() == 259 and time.monotonic() < deadline)
                try:
                    profile.inspect_database(raw, bootstrap, schema.FROM)
                    break
                except Exception:
                    time.sleep(0.2)
            profile.require(control._listeners(bootstrap["pg_port"]) == {pg.pid})
            before = snapshot(raw, bootstrap, schema.FROM, directory, "before")
            before_sha = control._write(directory / "before.json", before)
            binary = Path(bootstrap["pg_bin"])
            # Backup tools receive credentials only in their private child env.
            environment = host.child_environment() | {
                "PGHOST": "127.0.0.1",
                "PGPORT": str(url.port),
                "PGUSER": url.username,
                "PGPASSWORD": url.password,
                "PGDATABASE": url.database,
            }
            backup_seals = {
                name: profile.file_sha(binary / name) for name in ("pg_dump.exe", "pg_restore.exe")
            }
            backup_tools_sha = control._write(directory / "backup-tool-seals.json", backup_seals)
            dump = _process(
                [
                    str(binary / "pg_dump.exe"),
                    "--format=custom",
                    "--no-password",
                    "--file",
                    str(directory / "before.dump"),
                ],
                directory,
                "backup-dump",
                environment,
            )
            with (directory / "before.toc").open("xb") as toc:
                listing = _process(
                    [str(binary / "pg_restore.exe"), "--list", str(directory / "before.dump")],
                    directory,
                    "backup-list",
                    host.child_environment(),
                    stdout=toc,
                )
            profile.require(
                (directory / "before.dump").stat().st_size > 0
                and (directory / "before.toc").stat().st_size > 0
            )
            profile.require(
                all(profile.file_sha(binary / name) == sha for name, sha in backup_seals.items())
            )
            backup = {
                "archive_sha256": profile.file_sha(directory / "before.dump"),
                "toc_sha256": profile.file_sha(directory / "before.toc"),
                "dump": dump,
                "list": listing,
                "restore_tested": False,
            }
            # Existing formal CLI has static stderr and never prints its DSN.
            process = _process(
                [str(Path(sys.executable).absolute()), "-I", "-B", "-m", "laicai.platform.migrate"],
                directory,
                "migration",
                host.child_environment() | {"LAICAI_DATABASE_URL": raw},
            )
            after = snapshot(raw, bootstrap, schema.TO, directory, "after")
            schema.admit_snapshots(before, after, bootstrap)
            schema.admit_schema(
                schema.read_schema(directory, "before", before["schema_sha256"]),
                schema.read_schema(directory, "after", after["schema_sha256"]),
            )
            after_sha = control._write(directory / "after.json", after)
            profile.require(source_fingerprint() == source_sha)
            profile.require(
                profile.file_sha(
                    control.REPO / "backend/migrations/versions" / schema.MIGRATION_FILE
                )
                == migration_sha
            )
            profile.require(profile.pg_files(bootstrap) == previous.effective_document["pg_files"])
            stopping = True
            host.smart_stop(bootstrap, native, directory)
            profile.require(pg.wait() == native.exit_code() == 0)
            pg_identity = deepcopy(native.identity)
            native.close()
            profile.require(native.cleanup_confirmed is True)
            profile.require(not any(control._listeners(port) for port in ports))
            stop_sha = control._write(
                directory / "postgres-smart-stop.json",
                {
                    "contract": "monitor-schema-pg-stopped/v1",
                    "postgres": pg_identity,
                    "exit_code": 0,
                    "handles_closed": True,
                },
            )
            value = {
                "contract": schema.MIGRATION,
                "migration_id": directory.name,
                "root": str(previous.root),
                "predecessor": static._reference(previous),
                "review": review_ref,
                "base_profile_sha256": previous.base_seal,
                "bootstrap_sha256": previous.bootstrap_seal,
                "secret_sha256": previous.secret_seal,
                "database_identity": bootstrap["identity"],
                "data_dir": bootstrap["data_dir"],
                "ports": ports,
                "from_revision": schema.FROM,
                "to_revision": schema.TO,
                "source_sha256": source_sha,
                "migration_script_sha256": migration_sha,
                "pg_files": previous.effective_document["pg_files"],
                "started_at": started,
                "finished_at": control.now(),
                "before_sha256": before_sha,
                "after_sha256": after_sha,
                "backup": backup,
                "postgres": pg_identity,
                "migration_process": process,
                "postgres_exit_code": 0,
                "handles_closed": True,
                "smart_stop_sha256": stop_sha,
                "backup_tools_sha256": backup_tools_sha,
            }
            seal = control._write(directory / "migration.json", value)
            schema._migration(
                previous,
                {"migration_id": directory.name, "migration_sha256": seal},
                review_ref,
                source=source_sha,
                current=True,
            )
            return {"migration_id": directory.name, "migration_sha256": seal}
        except BaseException:
            # A failure is never retried or relabelled, even after smart cleanup.
            if owned and not stopping:
                stopping = True
                try:
                    host.smart_stop(bootstrap, native, directory)
                    profile.require(pg.wait() == 0)
                    native.close()
                    control._write(
                        directory / "separate-cleanup.json",
                        {
                            "contract": "monitor-schema-cleanup/v1",
                            "original_outcome": "unconfirmed",
                            "postgres_exit_code": 0,
                            "handles_closed": native.cleanup_confirmed is True,
                        },
                    )
                except BaseException:
                    _RETAINED.append((pg, native))
            else:
                _RETAINED.append((pg, native))
            raise
