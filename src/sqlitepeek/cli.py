"""Read-only SQLite schema inspection with fixed metadata queries."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys

MAX_BYTES = 256 * 1024 * 1024
MAX_OBJECTS = 200
MAX_NAME = 256
MAX_VM_STEPS = 1_000_000
SCHEMA_HEADER = b"SQLite format 3\x00"


class PeekError(ValueError):
    """Input or safe inspection failed."""


def _offline_path(path: Path) -> Path:
    try:
        resolved = path.resolve(strict=True)
        if not resolved.is_file():
            raise PeekError("input must be a regular SQLite database file")
        size = resolved.stat().st_size
        if size < len(SCHEMA_HEADER) or size > MAX_BYTES:
            raise PeekError("database must be between 16 bytes and 256 MiB")
        # Immutable mode cannot safely inspect a live database. Reject sidecars.
        for suffix in ("-wal", "-shm", "-journal"):
            if Path(str(resolved) + suffix).exists():
                raise PeekError("database sidecar detected; inspect a consistent offline copy instead")
        with resolved.open("rb") as source:
            if source.read(len(SCHEMA_HEADER)) != SCHEMA_HEADER:
                raise PeekError("not a SQLite 3 database file")
        return resolved
    except OSError as exc:
        raise PeekError("could not read the input database") from exc


def _configure(connection: sqlite3.Connection) -> None:
    # Extension loading is off by default and is never enabled by this tool.
    try:
        connection.enable_load_extension(False)
    except (AttributeError, sqlite3.NotSupportedError):
        # Python may be built without loadable extension support.
        pass
    connection.execute("PRAGMA query_only=ON")
    connection.execute("PRAGMA trusted_schema=OFF")
    trusted = connection.execute("PRAGMA trusted_schema").fetchone()
    readonly = connection.execute("PRAGMA query_only").fetchone()
    if trusted != (0,) or readonly != (1,):
        raise PeekError("SQLite build could not enforce required query-only/trusted-schema settings")


def inspect_schema(path: Path, *, limit: int = 100, table: str | None = None) -> dict:
    """Inspect only sqlite_master metadata. Never execute user SQL or query table contents."""
    if not 1 <= limit <= MAX_OBJECTS:
        raise PeekError(f"limit must be between 1 and {MAX_OBJECTS}")
    if table is not None and (not table or len(table) > MAX_NAME or "\x00" in table):
        raise PeekError(f"table filter must be 1–{MAX_NAME} characters without NUL")
    database = _offline_path(path)
    # as_uri percent-encodes '?' and '#' in real filenames before fixed options.
    # immutable avoids any locking/recovery writes; only consistent offline copies are supported.
    uri = database.as_uri() + "?mode=ro&immutable=1"
    connection = None
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=0.2)
        _configure(connection)
        callbacks_left = MAX_VM_STEPS // 1000

        def budget() -> int:
            nonlocal callbacks_left
            callbacks_left -= 1
            return int(callbacks_left <= 0)

        connection.set_progress_handler(budget, 1000)
        # No CREATE SQL definitions, row counts, table contents, or virtual table methods.
        # Bound names in SQL; do not accidentally print an enormous metadata field.
        query = """
            SELECT type, substr(name,1,?), substr(tbl_name,1,?),
                   length(name)>?, length(tbl_name)>?
            FROM main.sqlite_master
            WHERE type IN ('table','view','index','trigger')
        """
        parameters: list[int | str] = [MAX_NAME, MAX_NAME, MAX_NAME, MAX_NAME]
        if table is not None:
            query += " AND tbl_name = ?"
            parameters.append(table)
        query += " ORDER BY type, name LIMIT ?"
        parameters.append(limit + 1)
        rows = connection.execute(query, parameters).fetchall()
        truncated = len(rows) > limit
        objects = [
            {"type": kind, "name": name, "table": owner,
             "name_truncated": bool(name_truncated), "table_truncated": bool(owner_truncated)}
            for kind, name, owner, name_truncated, owner_truncated in rows[:limit]
        ]
        return {"read_only": True, "offline_snapshot": True, "objects": objects,
                "returned": len(objects), "truncated": truncated, "limit": limit}
    except sqlite3.Error as exc:
        # Avoid printing raw database-controlled error messages/SQL.
        raise PeekError("SQLite metadata inspection failed (corrupt, unsupported or resource-limited database)") from exc
    finally:
        if connection is not None:
            connection.close()


def main(argv: list[str] | None = None) -> int:
    from . import __version__
    parser = argparse.ArgumentParser(prog="sqlitepeek", description="Read-only schema overview of a consistent offline SQLite database")
    parser.add_argument("--version", action="version", version=f"sqlitepeek {__version__}")
    parser.add_argument("file", type=Path)
    parser.add_argument("--table", help="Only objects with this exact owning table/view name")
    parser.add_argument("--limit", type=int, default=100, help=f"Return at most {MAX_OBJECTS} objects")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        report = inspect_schema(args.file, limit=args.limit, table=args.table)
    except PeekError as exc:
        if args.json:
            print(json.dumps({"read_only": True, "error": str(exc)}))
        else:
            print(f"Inspection failed: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print("Offline SQLite schema (read-only)")
        for obj in report["objects"]:
            name = json.dumps(obj["name"], ensure_ascii=True)
            owner = json.dumps(obj["table"], ensure_ascii=True)
            name += " [truncated]" if obj["name_truncated"] else ""
            owner += " [truncated]" if obj["table_truncated"] else ""
            print(f"{obj['type']:<7} {name}  owner={owner}")
        print(f"{report['returned']} schema objects shown" + (" (more exist)" if report["truncated"] else ""))
    return 1 if report["truncated"] else 0
