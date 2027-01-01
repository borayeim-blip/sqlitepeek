# SQLitePeek

**Inspect an offline SQLite database's structure without looking at its data.**

SQLitePeek is a Python 3.10+ CLI with no runtime dependencies. It lists table, view, index and trigger names with owning table relationships, including system-generated schema objects. It does not execute user-supplied SQL, access table rows, count records, run virtual table methods, print CREATE definitions, load extensions, modify databases or use the network.

## Install

When the repository is published:

```bash
python -m pip install git+https://github.com/borayeim-blip/sqlitepeek.git
sqlitepeek --version
```

From a local checkout, run `python -m pip install .`. You can also use `python -m sqlitepeek`.

## Usage

```bash
sqlitepeek offline-copy.db
sqlitepeek offline-copy.db --table users
sqlitepeek offline-copy.db --limit 50 --json
```

The table option compares an exact owning-name value using SQL parameter binding; it is not SQL or a wildcard. Output includes metadata names only (schema names can themselves contain sensitive information, so share reports carefully). Plain output escapes control characters; JSON is machine-readable.

## Important safety requirements

Inspect a **consistent offline snapshot** of a SQLite 3 file. Do not point SQLitePeek at an actively written database or copy a live database file without its database's supported backup process. It uses a percent-encoded file URI with `mode=ro&immutable=1` (no recovery/locking writes, assumes the file cannot change), enforces `query_only=ON` and `trusted_schema=OFF`, and refuses files with existing WAL/SHM/journal sidecars. It cannot guarantee another process will not modify the file while it is open. Use a separate consistent snapshot from your database's normal backup workflow.

The underlying SQLite library must support trusted_schema (SQLite 3.31+). The tool stops if required settings cannot be verified. Use an up-to-date supported Python/SQLite build; this utility is not a forensic parser or a security sandbox for arbitrary malicious database files.

Limits: 256 MiB file size, 200 returned objects (default 100), names truncated to 256 characters, and approximately one million SQLite virtual machine steps for the fixed metadata query. Results may be truncated; no detailed column/index definitions, table data, migrations, integrity checks or database editing are included. Encrypted databases and inconsistent, malformed, or unsupported files are rejected.

| Exit code | Meaning |
| --- | --- |
| 0 | Metadata inspection succeeded |
| 1 | Metadata inspection succeeded but object output was truncated |
| 2 | Input/configuration/SQLite inspection error |

## Development

```bash
python -m pip install .
python -m unittest discover -s tests -v
```

CI is configured for Ubuntu, Windows and macOS on Python 3.10 and 3.13.

MIT — YEIM BORA.
