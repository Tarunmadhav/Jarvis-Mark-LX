"""One SQLite file: message log, audit log, token usage, memories, tasks."""
import sqlite3
import threading
from pathlib import Path

import sqlite_vec

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY, ts REAL, msg_id TEXT, reply_to TEXT,
    type TEXT, src TEXT, dst TEXT, action TEXT, payload TEXT);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, ts REAL, agent TEXT, action TEXT, args TEXT,
    tier TEXT, decision TEXT, result TEXT);
CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY, ts REAL, provider TEXT, model TEXT, task TEXT,
    prompt_tokens INTEGER, completion_tokens INTEGER);
CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY, ts REAL, updated REAL, type TEXT, text TEXT,
    source TEXT, embedding BLOB);
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, ts REAL, name TEXT, kind TEXT, every_minutes INTEGER,
    daily_at TEXT, next_run REAL, steps TEXT, enabled INTEGER DEFAULT 1);
"""


class DB:
    def __init__(self, path: Path | str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self.conn.enable_load_extension(True)
        sqlite_vec.load(self.conn)
        self.conn.enable_load_extension(False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def insert(self, table: str, **row) -> int:
        cols = ",".join(row)
        marks = ",".join("?" * len(row))
        with self.lock:
            return self.conn.execute(f"INSERT INTO {table}({cols}) VALUES({marks})", tuple(row.values())).lastrowid

    def close(self) -> None:
        with self.lock:  # closing under a running statement crashes the whole process
            self.conn.close()
