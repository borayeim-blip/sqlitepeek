from contextlib import redirect_stdout, redirect_stderr
from hashlib import sha256
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from sqlitepeek.cli import PeekError, inspect_schema, main, _configure


class FixtureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)
        self.path = self.dir / "test # snapshot.db"
        con = sqlite3.connect(self.path)
        try:
            con.executescript("""
                CREATE TABLE users(id INTEGER PRIMARY KEY, email TEXT);
                CREATE INDEX ix_users_email ON users(email);
                CREATE VIEW visible_users AS SELECT id FROM users;
                CREATE TRIGGER noop AFTER INSERT ON users BEGIN SELECT 1; END;
                INSERT INTO users(email) VALUES ('private-row-value@example.invalid');
            """)
            con.commit()
        finally:
            con.close()

    def test_overview_and_no_row_content(self):
        result = inspect_schema(self.path)
        self.assertEqual({x["type"] for x in result["objects"]}, {"table", "index", "view", "trigger"})
        self.assertEqual(result["returned"], 4)
        self.assertNotIn("private-row-value", json.dumps(result))
        self.assertFalse(result["truncated"])

    def test_no_database_or_sidecar_mutation(self):
        before = sha256(self.path.read_bytes()).digest()
        files = sorted(p.name for p in self.dir.iterdir())
        inspect_schema(self.path)
        self.assertEqual(sha256(self.path.read_bytes()).digest(), before)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), files)

    def test_exact_table_binding(self):
        result = inspect_schema(self.path, table="users")
        self.assertEqual({x["type"] for x in result["objects"]}, {"table", "index", "trigger"})
        self.assertEqual(inspect_schema(self.path, table="users' OR 1=1 --")["returned"], 0)

    def test_limit(self):
        result = inspect_schema(self.path, limit=2)
        self.assertEqual(result["returned"], 2)
        self.assertTrue(result["truncated"])
        with self.assertRaises(PeekError):
            inspect_schema(self.path, limit=201)

    def test_sidecars_rejected(self):
        for suffix in ("-wal", "-shm", "-journal"):
            with self.subTest(suffix=suffix):
                side = Path(str(self.path) + suffix)
                side.write_bytes(b"fixture")
                try:
                    with self.assertRaises(PeekError):
                        inspect_schema(self.path)
                finally:
                    side.unlink()

    def test_missing_and_invalid_file(self):
        for filename in ("missing.db", "empty.db", "bad.db"):
            p = self.dir / filename
            if filename == "empty.db":
                p.write_bytes(b"")
            elif filename == "bad.db":
                p.write_bytes(b"X" * 100)
            with self.assertRaises(PeekError):
                inspect_schema(p)
        bad = self.dir / "corrupt.db"
        bad.write_bytes(b"SQLite format 3\0" + b"\x00"*100)
        with self.assertRaises(PeekError):
            inspect_schema(bad)

    def test_size_bound(self):
        with patch("sqlitepeek.cli.MAX_BYTES", 100):
            with self.assertRaises(PeekError):
                inspect_schema(self.path)

    def test_names_are_bounded_and_plain_escaped(self):
        con = sqlite3.connect(self.path)
        try:
            con.execute('CREATE TABLE "' + ('x'*300) + '"(id)')
            con.execute('CREATE TABLE "tab\tcontrol"(id)')
            con.commit()
        finally:
            con.close()
        result = inspect_schema(self.path)
        long = next(x for x in result["objects"] if x["name"].startswith("x"*20))
        self.assertEqual(len(long["name"]), 256)
        self.assertTrue(long["name_truncated"])
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main([str(self.path)]), 0)
        self.assertNotIn("tab\tcontrol", out.getvalue())
        self.assertIn("tab\\tcontrol", out.getvalue())

    def test_configuration(self):
        con = sqlite3.connect(":memory:")
        try:
            _configure(con)
            self.assertEqual(con.execute("PRAGMA query_only").fetchone(), (1,))
            self.assertEqual(con.execute("PRAGMA trusted_schema").fetchone(), (0,))
            with self.assertRaises(sqlite3.OperationalError):
                con.execute("CREATE TABLE blocked(id)")
        finally:
            con.close()

    def test_no_user_sql_or_row_queries(self):
        real_connect = sqlite3.connect
        statements = []
        connect_args = []
        def connect(*args, **kwargs):
            connect_args.append((args, kwargs))
            con = real_connect(*args, **kwargs)
            con.set_trace_callback(statements.append)
            return con
        with patch("sqlitepeek.cli.sqlite3.connect", side_effect=connect):
            inspect_schema(self.path, table="users")
        self.assertIn("?mode=ro&immutable=1", connect_args[0][0][0])
        self.assertIn("%23", connect_args[0][0][0])
        self.assertTrue(connect_args[0][1]["uri"])
        queries = [q.upper().strip() for q in statements if q.upper().strip().startswith("SELECT")]
        self.assertEqual(len(queries), 1)
        self.assertIn("FROM MAIN.SQLITE_MASTER", queries[0])
        self.assertNotIn("FROM USERS", queries[0])

    def test_cli_json_and_truncation(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main([str(self.path), "--limit", "1", "--json"]), 1)
        self.assertTrue(json.loads(out.getvalue())["truncated"])

    def test_cli_error(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main([str(self.dir / "missing"), "--json"]), 2)
        self.assertIn("error", json.loads(out.getvalue()))


if __name__ == "__main__":
    unittest.main()
