from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from .config import Settings


class Store:
    def __init__(self, directory: Path):
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.settings_lock = threading.RLock()
        self.directory = directory
        self.path = directory / "familysubs.sqlite3"
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS items (
                    id TEXT PRIMARY KEY, path TEXT UNIQUE NOT NULL, title TEXT NOT NULL,
                    fingerprint TEXT NOT NULL, size INTEGER NOT NULL, modified REAL NOT NULL,
                    available INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, item_id TEXT NOT NULL,
                    signature TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued',
                    stage TEXT NOT NULL DEFAULT 'Waiting', progress INTEGER NOT NULL DEFAULT 0,
                    message TEXT NOT NULL DEFAULT '', output TEXT, warnings TEXT NOT NULL DEFAULT '[]',
                    languages TEXT NOT NULL DEFAULT '',
                    created REAL NOT NULL, updated REAL NOT NULL
                );
                CREATE INDEX IF NOT EXISTS jobs_item ON jobs(item_id, id DESC);
                CREATE INDEX IF NOT EXISTS jobs_signature ON jobs(item_id, signature);
                CREATE TABLE IF NOT EXISTS sessions (hash TEXT PRIMARY KEY, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS item_preferences (item_id TEXT PRIMARY KEY, options TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS subtitle_downloads (file_id INTEGER PRIMARY KEY, content TEXT NOT NULL, created REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS provider_downloads (
                    provider TEXT NOT NULL, file_id TEXT NOT NULL, content TEXT NOT NULL,
                    created REAL NOT NULL, PRIMARY KEY (provider, file_id)
                );
                CREATE TABLE IF NOT EXISTS translations (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS libraries (
                    key TEXT PRIMARY KEY, title TEXT NOT NULL, kind TEXT NOT NULL, source TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS catalog (
                    key TEXT PRIMARY KEY, library_key TEXT NOT NULL, kind TEXT NOT NULL,
                    title TEXT NOT NULL, sort_title TEXT NOT NULL, year INTEGER,
                    summary TEXT NOT NULL DEFAULT '', thumb TEXT NOT NULL DEFAULT '', added_at REAL NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS catalog_ids (
                    entity_key TEXT PRIMARY KEY, imdb_id TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS plex_entries (
                    entry_key TEXT PRIMARY KEY, rating_key TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS catalog_files (
                    item_id TEXT NOT NULL, entry_key TEXT NOT NULL, entity_key TEXT NOT NULL,
                    title TEXT NOT NULL, season INTEGER, episode INTEGER, resolution TEXT NOT NULL DEFAULT '',
                    duration INTEGER NOT NULL DEFAULT 0, added_at REAL NOT NULL DEFAULT 0,
                    PRIMARY KEY (item_id,entry_key)
                );
                CREATE INDEX IF NOT EXISTS catalog_library ON catalog(library_key);
                CREATE INDEX IF NOT EXISTS catalog_entity ON catalog_files(entity_key);
            """)
            if "languages" not in {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}:
                db.execute("ALTER TABLE jobs ADD COLUMN languages TEXT NOT NULL DEFAULT ''")
            if "notes" not in {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}:
                db.execute("ALTER TABLE jobs ADD COLUMN notes TEXT NOT NULL DEFAULT '[]'")
            if "options" not in {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}:
                db.execute("ALTER TABLE jobs ADD COLUMN options TEXT NOT NULL DEFAULT '{}'")
        try:
            self.path.chmod(0o600)
        except OSError:
            pass

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def get(self, key, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key, value):
        with self.connect() as db:
            db.execute("INSERT OR REPLACE INTO kv VALUES (?,?)", (key, json.dumps(value)))

    def backup(self, destination: Path):
        """Create a consistent, private SQLite snapshot without overwriting a backup."""
        destination = Path(destination).expanduser().resolve()
        destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Reserve the name before connecting: SQLite otherwise silently opens an existing file.
        with destination.open("xb"):
            pass
        try:
            destination.chmod(0o600)
            with self.connect() as source, sqlite3.connect(destination) as target:
                source.backup(target)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
        return destination

    def settings(self):
        return Settings(**self.get("settings", {}))

    def rows(self, sql, args=()):
        with self.connect() as db:
            return [dict(row) for row in db.execute(sql, args)]
