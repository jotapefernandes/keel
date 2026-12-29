"""Estado local em SQLite."""
from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from .models import Course, Event, ItemRow

SCHEMA = """
CREATE TABLE courses(id INTEGER PRIMARY KEY, shortname TEXT, fullname TEXT, dirname TEXT,
    first_synced TEXT, announcements_synced TEXT);
CREATE TABLE items(key TEXT PRIMARY KEY, course_id INTEGER, parent_key TEXT, kind TEXT,
    cmid INTEGER, number INTEGER, suffix TEXT, title TEXT, relpath TEXT, remote_pos INTEGER,
    filename TEXT, timemodified INTEGER, filesize INTEGER, sha256 TEXT, status TEXT,
    first_seen TEXT, last_seen TEXT, remote_parent TEXT, checked_at TEXT);
CREATE TABLE meta(name TEXT PRIMARY KEY, value TEXT);
CREATE INDEX items_course ON items(course_id);
CREATE TABLE versions(id INTEGER PRIMARY KEY, key TEXT, relpath TEXT, filename TEXT,
    timemodified INTEGER, filesize INTEGER, sha256 TEXT, downloaded_at TEXT);
CREATE TABLE events(id INTEGER PRIMARY KEY, kind TEXT, course_id INTEGER, course_name TEXT,
    title TEXT, relpath TEXT, created_at TEXT, notified_at TEXT);
CREATE TABLE announcements(discussion_id INTEGER PRIMARY KEY, course_id INTEGER,
    subject TEXT, modified INTEGER);
PRAGMA user_version=1;
"""

_EVENT_COLS = "id, kind, course_id, course_name, title, relpath, created_at"
# Chaves sao unicas por cmid/secao no site inteiro, entao 'key' basta como PK.


class Store:
    def __init__(self, db_path: Path) -> None:
        if str(db_path) == ":memory:":
            self.db = sqlite3.connect(":memory:")
        else:
            db_path = Path(db_path)
            db_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            if not db_path.exists():
                os.close(os.open(str(db_path), os.O_CREAT | os.O_WRONLY, 0o600))
            self.db = sqlite3.connect(str(db_path), timeout=30)
        self.db.row_factory = sqlite3.Row
        if self.db.execute("PRAGMA user_version").fetchone()[0] == 0:
            self.db.executescript("BEGIN;" + SCHEMA + "COMMIT;")
        self._migrate()

    def _migrate(self) -> None:
        """Bancos de versoes anteriores ganham as colunas novas (as antigas continuam valendo)."""
        if "author" not in {r[1] for r in self.db.execute("PRAGMA table_info(items)")}:
            try:
                self.db.execute("ALTER TABLE items ADD COLUMN author TEXT")
                self.db.commit()
            except sqlite3.OperationalError as error:  # outro processo acabou de criar
                if "duplicate column" not in str(error):
                    raise

    @classmethod
    def snapshot(cls, db_path: Path) -> Store:
        """Copia em memoria (para dry_run): nada e gravado no disco."""
        store = cls(":memory:")
        db_path = Path(db_path).absolute()
        if db_path.exists():
            source = sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=30)
            try:
                if source.execute("PRAGMA user_version").fetchone()[0]:
                    source.backup(store.db)
                    store._migrate()
            finally:
                source.close()
        return store

    def __enter__(self) -> Store:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self) -> None:
        self.db.close()

    def commit(self) -> None:
        self.db.commit()

    def courses(self) -> list[Course]:
        rows = self.db.execute("SELECT id, shortname, fullname, dirname FROM courses ORDER BY fullname, id")
        return [Course(*tuple(r)) for r in rows]

    def items(self, course_id: int) -> list[ItemRow]:
        rows = self.db.execute(
            "SELECT key, course_id, parent_key, kind, number, suffix, title, relpath, remote_pos,"
            " status, first_seen, last_seen, remote_parent FROM items WHERE course_id=?"
            " ORDER BY remote_pos, number, suffix, key", (course_id,))
        return [ItemRow(*tuple(r)) for r in rows]

    def files(self, course_id: int) -> list:
        """Arquivos e links baixados, na ordem de estudo."""
        return self.db.execute(
            "SELECT key, title, relpath, author, first_seen FROM items WHERE course_id=?"
            " AND kind IN ('file','link') AND relpath IS NOT NULL ORDER BY remote_pos, key", (course_id,)).fetchall()

    def records(self, course_id: int) -> dict[str, dict]:
        rows = self.db.execute("SELECT * FROM items WHERE course_id=?", (course_id,))
        return {r["key"]: dict(r) for r in rows}

    def put(self, record: dict) -> None:
        cols = list(record)
        self.db.execute("INSERT OR REPLACE INTO items(%s) VALUES(%s)" % (
            ",".join(cols), ",".join("?" * len(cols))), [record[c] for c in cols])

    def relocate(self, course_id: int, old: str, new: str) -> None:
        """A pasta da disciplina mudou de lugar: reescreve os caminhos."""
        for table, where in (("items", "course_id=?"), ("events", "course_id=?"),
                             ("versions", "key IN (SELECT key FROM items WHERE course_id=?)")):
            self.db.execute(
                "UPDATE %s SET relpath = ? || substr(relpath, ?) WHERE %s AND substr(relpath, 1, ?) = ?"
                % (table, where), (new, len(old) + 1, course_id, len(old) + 1, old + "/"))
        self.db.execute("UPDATE courses SET dirname=? WHERE id=?", (new, course_id))

    def delete(self, key: str) -> None:
        self.db.execute("DELETE FROM items WHERE key=?", (key,))

    def add_version(self, record: dict, when: str) -> None:
        self.db.execute(
            "INSERT INTO versions(key, relpath, filename, timemodified, filesize, sha256, downloaded_at)"
            " VALUES(?,?,?,?,?,?,?)",
            (record["key"], record["relpath"], record["filename"], record["timemodified"],
             record["filesize"], record["sha256"], when))

    def version_count(self, key: str) -> int:
        return self.db.execute("SELECT COUNT(*) FROM versions WHERE key=?", (key,)).fetchone()[0]

    def add_event(self, kind: str, course_id: int, course_name: str, title: str,
                  relpath: str | None, created_at: str) -> Event:
        cur = self.db.execute(
            "INSERT INTO events(kind, course_id, course_name, title, relpath, created_at)"
            " VALUES(?,?,?,?,?,?)", (kind, course_id, course_name, title, relpath, created_at))
        return Event(cur.lastrowid, kind, course_id, course_name, title, relpath, created_at)

    def pending_events(self) -> list[Event]:
        rows = self.db.execute("SELECT %s FROM events WHERE notified_at IS NULL ORDER BY id" % _EVENT_COLS)
        return [Event(*tuple(r)) for r in rows]

    def recent_events(self, course_id: int, limit: int = 100) -> list[Event]:
        rows = self.db.execute(
            "SELECT %s FROM events WHERE course_id=? ORDER BY id DESC LIMIT ?" % _EVENT_COLS,
            (course_id, limit))
        return [Event(*tuple(r)) for r in rows]

    def mark_notified(self, ids: list[int]) -> None:
        self.db.executemany(
            "UPDATE events SET notified_at=strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE id=?",
            [(i,) for i in ids])
        self.db.commit()
