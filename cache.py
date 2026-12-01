"""Remembers each file's metadata, hashes and fingerprints between scans, so a repeat scan only reads new or
changed files.

One SQLite file. An entry is used only while the file's path, size and exact modified time are unchanged, so an
edited, replaced or touched file is read again. Values are plain bytes (JSON or NumPy arrays saved without pickle),
so a damaged or tampered cache can't run code: at worst it's ignored.
"""

import io
import json
import os
import sqlite3
from pathlib import Path

try:
    import numpy as np
except ImportError:
    np = None


class Cache:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        try:
            self._db.execute("CREATE TABLE IF NOT EXISTS entries (path TEXT, kind TEXT, size INTEGER, mtime INTEGER, "
                             "value BLOB, PRIMARY KEY (path, kind))")
        except sqlite3.DatabaseError:  # not a database any more: start again
            self._db.close()
            path.unlink(missing_ok=True)
            self._db = sqlite3.connect(str(path), check_same_thread=False)
            self._db.execute("CREATE TABLE entries (path TEXT, kind TEXT, size INTEGER, mtime INTEGER, value BLOB, "
                             "PRIMARY KEY (path, kind))")
        self._stats: dict[str, tuple[int, int]] = {}
        self._pending = 0
        self.hits = self.misses = 0

    def _key(self, p: Path) -> tuple[str, int, int] | None:
        s = str(p)
        if s not in self._stats:
            try:
                st = os.stat(s)
            except OSError:
                return None
            self._stats[s] = (st.st_size, st.st_mtime_ns)
        return (s, *self._stats[s])

    def get(self, p: Path, kind: str) -> bytes | None:
        k = self._key(p)
        if k is None:
            return None
        try:
            row = self._db.execute("SELECT value FROM entries WHERE path=? AND kind=? AND size=? AND mtime=?",
                                   (k[0], kind, k[1], k[2])).fetchone()
        except sqlite3.DatabaseError:
            row = None
        if row is None:
            self.misses += 1
            return None
        self.hits += 1
        return row[0]

    def put(self, p: Path, kind: str, value: bytes) -> None:
        k = self._key(p)
        if k is None:
            return
        try:
            self._db.execute("INSERT OR REPLACE INTO entries VALUES (?, ?, ?, ?, ?)", (k[0], kind, k[1], k[2], value))
            self._pending += 1
            if self._pending >= 200:
                self._db.commit()
                self._pending = 0
        except sqlite3.DatabaseError:
            pass

    def forget_missing(self, root: Path, seen: set[Path]) -> None:
        """Drop entries for files under `root` that this scan didn't find (deleted, moved or renamed)."""
        prefix = str(root).rstrip("\\/") + os.sep
        keep = {str(p) for p in seen}
        try:
            rows = self._db.execute("SELECT DISTINCT path FROM entries WHERE substr(path, 1, ?) = ?",
                                    (len(prefix), prefix)).fetchall()
            gone = [(r[0],) for r in rows if r[0] not in keep]
            self._db.executemany("DELETE FROM entries WHERE path=?", gone)
        except sqlite3.DatabaseError:
            pass

    def close(self) -> None:
        try:
            self._db.commit()
        finally:
            self._db.close()


# ---------- encoding ----------

def to_json(value) -> bytes:
    return json.dumps(value).encode()


def from_json(raw: bytes):
    return json.loads(raw.decode())


def to_arrays(**arrays) -> bytes:
    buf = io.BytesIO()
    np.savez(buf, **arrays)
    return buf.getvalue()


def from_arrays(raw: bytes) -> dict:
    with np.load(io.BytesIO(raw), allow_pickle=False) as z:
        return {k: z[k] for k in z.files}
