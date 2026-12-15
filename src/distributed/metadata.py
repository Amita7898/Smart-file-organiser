"""Local SQLite metadata. Short serialized transactions; no network calls here."""
import sqlite3
import threading
import time

SCHEMA = '''
CREATE TABLE IF NOT EXISTS files (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL,
 mtime_ns INTEGER NOT NULL, replicas INTEGER NOT NULL, state TEXT NOT NULL,
 created REAL NOT NULL, committed REAL);
CREATE TABLE IF NOT EXISTS nodes (
 id TEXT PRIMARY KEY, endpoint TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
 health TEXT NOT NULL DEFAULT 'unknown', last_seen REAL, used_bytes INTEGER DEFAULT 0,
 free_bytes INTEGER DEFAULT 0, failures INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS replicas (
 file_id TEXT REFERENCES files(id), node_id TEXT REFERENCES nodes(id),
 state TEXT NOT NULL, verified REAL, PRIMARY KEY(file_id,node_id));
CREATE TABLE IF NOT EXISTS operations (
 id TEXT PRIMARY KEY, file_id TEXT REFERENCES files(id), fingerprint TEXT NOT NULL,
 state TEXT NOT NULL, error TEXT, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, time REAL NOT NULL, kind TEXT NOT NULL,
 file_id TEXT, node_id TEXT, detail TEXT NOT NULL);
PRAGMA user_version=1;
'''


class Metadata:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.connection = sqlite3.connect(path, check_same_thread=False, timeout=10)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute('PRAGMA journal_mode=WAL')
        self.connection.execute('PRAGMA synchronous=FULL')
        self.connection.execute('PRAGMA foreign_keys=ON')
        version = self.connection.execute('PRAGMA user_version').fetchone()[0]
        if version not in (0, 1):
            raise ValueError('Unsupported metadata schema')
        self.connection.executescript(SCHEMA)

    def rows(self, sql, args=()):
        with self.lock:
            return [dict(row) for row in self.connection.execute(sql, args)]

    def execute(self, sql, args=()):
        with self.lock, self.connection:
            self.connection.execute(sql, args)

    def event(self, kind, detail, file_id=None, node_id=None):
        self.execute('INSERT INTO events(time,kind,file_id,node_id,detail) VALUES(?,?,?,?,?)',
                     (time.time(), kind, file_id, node_id, detail[:500]))

    def close(self):
        with self.lock:
            self.connection.close()
