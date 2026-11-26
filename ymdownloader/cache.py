"""SQLite-кэш метаданных и история загрузок."""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .models import TrackData

log = logging.getLogger(__name__)


@dataclass(slots=True)
class HistoryEntry:
    track_id: str
    path: str
    quality: str
    downloaded_at: float
    size: int
    title: str = ""
    artist: str = ""
    album: str = ""
    duration_ms: int = 0
    cover_uri: str | None = None

    @property
    def exists(self) -> bool:
        return bool(self.path) and Path(self.path).exists()


_SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
CREATE TABLE IF NOT EXISTS meta_cache (
    key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at REAL NOT NULL,
    accessed_at REAL NOT NULL,
    bytes INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_meta_accessed ON meta_cache(accessed_at);
CREATE INDEX IF NOT EXISTS idx_meta_kind ON meta_cache(kind);
CREATE TABLE IF NOT EXISTS downloads (
    track_id TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    quality TEXT NOT NULL DEFAULT '',
    downloaded_at REAL NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL DEFAULT '',
    artist TEXT NOT NULL DEFAULT '',
    album TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL DEFAULT 0,
    cover_uri TEXT
);
CREATE INDEX IF NOT EXISTS idx_downloads_date ON downloads(downloaded_at DESC);
"""


class Cache:
    """Потокобезопасный доступ к локальной базе."""

    def __init__(self, db_path: str | Path, max_bytes: int = 256 * 1024 * 1024):
        self.db_path = Path(db_path)
        self.max_bytes = max(32 * 1024 * 1024, int(max_bytes))
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._open()

    # ------------------------------------------------------------------ setup
    def _open(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._conn = self._connect()
        except sqlite3.DatabaseError as exc:
            log.error("База кэша повреждена (%s), пересоздаю", exc)
            backup = self.db_path.with_name(f"{self.db_path.name}.corrupt-{int(time.time())}")
            try:
                os.replace(self.db_path, backup)
            except OSError:
                pass
            self._conn = self._connect()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.executescript(_SCHEMA)
        return conn

    @property
    def conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = self._connect()
        return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None

    # ------------------------------------------------------------------ metadata cache
    def meta_get(self, key: str, ttl_seconds: int | None = None) -> dict[str, Any] | None:
        """Возвращает свежее значение либо None."""
        now = time.time()
        with self._lock:
            try:
                row = self.conn.execute(
                    "SELECT payload, created_at FROM meta_cache WHERE key = ?", (key,)
                ).fetchone()
                if row is None:
                    return None
                if ttl_seconds is not None and ttl_seconds > 0 and now - row["created_at"] > ttl_seconds:
                    return None
                self.conn.execute("UPDATE meta_cache SET accessed_at = ? WHERE key = ?", (now, key))
                self.conn.commit()
                return json.loads(row["payload"])
            except (sqlite3.Error, ValueError) as exc:
                log.warning("Ошибка чтения кэша %s: %s", key, exc)
                return None

    def meta_get_stale(self, key: str) -> dict[str, Any] | None:
        """Возвращает значение независимо от TTL (fallback при сетевой ошибке)."""
        with self._lock:
            try:
                row = self.conn.execute(
                    "SELECT payload FROM meta_cache WHERE key = ?", (key,)
                ).fetchone()
                return json.loads(row["payload"]) if row else None
            except (sqlite3.Error, ValueError):
                return None

    def meta_put(self, key: str, kind: str, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
        now = time.time()
        with self._lock:
            try:
                self.conn.execute(
                    """
                    INSERT INTO meta_cache(key, kind, payload, created_at, accessed_at, bytes)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        kind = excluded.kind,
                        payload = excluded.payload,
                        created_at = excluded.created_at,
                        accessed_at = excluded.accessed_at,
                        bytes = excluded.bytes
                    """,
                    (key, kind, raw, now, now, len(raw.encode("utf-8"))),
                )
                self.conn.commit()
            except sqlite3.Error as exc:
                log.warning("Ошибка записи кэша %s: %s", key, exc)
        self.prune(self.max_bytes)

    def meta_delete(self, key: str) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM meta_cache WHERE key = ?", (key,))

    def meta_clear(self, kind: str | None = None) -> None:
        with self._lock, self.conn:
            if kind:
                self.conn.execute("DELETE FROM meta_cache WHERE kind = ?", (kind,))
            else:
                self.conn.execute("DELETE FROM meta_cache")

    def meta_keys(self, prefix: str = "", kind: str | None = None) -> list[str]:
        with self._lock:
            try:
                if kind is not None:
                    rows = self.conn.execute(
                        "SELECT key FROM meta_cache WHERE kind = ? AND key LIKE ?", (kind, prefix + "%")
                    ).fetchall()
                else:
                    rows = self.conn.execute(
                        "SELECT key FROM meta_cache WHERE key LIKE ?", (prefix + "%",)
                    ).fetchall()
                return [r["key"] for r in rows]
            except sqlite3.Error:
                return []

    def prune(self, max_bytes: int | None = None) -> int:
        """Удаляет давно использованные записи, пока размер не станет < 90% лимита."""
        limit = int(max_bytes if max_bytes is not None else self.max_bytes)
        self.max_bytes = max(32 * 1024 * 1024, limit)
        target = int(self.max_bytes * 0.9)
        with self._lock:
            try:
                total = self.conn.execute("SELECT COALESCE(SUM(bytes), 0) AS s FROM meta_cache").fetchone()["s"]
                if total <= target:
                    return 0
                removed = 0
                rows = self.conn.execute(
                    "SELECT key, bytes FROM meta_cache ORDER BY accessed_at ASC"
                ).fetchall()
                for row in rows:
                    if total <= target:
                        break
                    self.conn.execute("DELETE FROM meta_cache WHERE key = ?", (row["key"],))
                    total -= row["bytes"]
                    removed += 1
                self.conn.commit()
                log.debug("Кэш очищен: удалено %d записей", removed)
                return removed
            except sqlite3.Error as exc:
                log.warning("Не удалось очистить кэш: %s", exc)
                return 0

    # ------------------------------------------------------------------ history
    def history_add(self, track: TrackData, path: str | Path, quality: str, size: int) -> None:
        with self._lock, self.conn:
            self.conn.execute(
                """
                INSERT INTO downloads(track_id, path, quality, downloaded_at, size,
                                      title, artist, album, duration_ms, cover_uri)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(track_id) DO UPDATE SET
                    path = excluded.path,
                    quality = excluded.quality,
                    downloaded_at = excluded.downloaded_at,
                    size = excluded.size,
                    title = excluded.title,
                    artist = excluded.artist,
                    album = excluded.album,
                    duration_ms = excluded.duration_ms,
                    cover_uri = excluded.cover_uri
                """,
                (
                    track.id,
                    str(path),
                    quality,
                    time.time(),
                    int(size or 0),
                    track.title,
                    track.artists,
                    track.album,
                    int(track.duration_ms or 0),
                    track.cover_uri,
                ),
            )

    def history_get(self, track_id: str) -> HistoryEntry | None:
        with self._lock:
            try:
                row = self.conn.execute(
                    "SELECT * FROM downloads WHERE track_id = ?", (track_id,)
                ).fetchone()
                return self._history_row(row) if row else None
            except sqlite3.Error:
                return None

    def history_ids(self) -> set[str]:
        with self._lock:
            try:
                rows = self.conn.execute("SELECT track_id FROM downloads").fetchall()
                return {r["track_id"] for r in rows}
            except sqlite3.Error:
                return set()

    def history_quality_map(self, existing_only: bool = False) -> dict[str, str]:
        """Качества из истории загрузок.

        При ``existing_only=True`` записи, чьи файлы удалены или перемещены,
        не попадают в результат — иначе интерфейс показывает «Скачан» для
        треков, которых нет на диске.
        """
        with self._lock:
            try:
                rows = self.conn.execute(
                    "SELECT track_id, quality, path FROM downloads"
                ).fetchall()
            except sqlite3.Error:
                return {}
        return {
            r["track_id"]: r["quality"]
            for r in rows
            if not existing_only or (r["path"] and Path(r["path"]).exists())
        }

    def history_all(self, limit: int = 500) -> list[HistoryEntry]:
        with self._lock:
            try:
                rows = self.conn.execute(
                    "SELECT * FROM downloads ORDER BY downloaded_at DESC LIMIT ?", (limit,)
                ).fetchall()
                return [self._history_row(r) for r in rows]
            except sqlite3.Error:
                return []

    def history_delete(self, track_id: str) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM downloads WHERE track_id = ?", (track_id,))

    def history_clear(self) -> None:
        with self._lock, self.conn:
            self.conn.execute("DELETE FROM downloads")

    def cleanup_missing_files(self) -> int:
        """Убирает из истории записи, файлы которых больше не существуют."""
        removed = 0
        with self._lock:
            try:
                rows = self.conn.execute("SELECT track_id, path FROM downloads").fetchall()
                for row in rows:
                    if not Path(row["path"]).exists():
                        self.conn.execute("DELETE FROM downloads WHERE track_id = ?", (row["track_id"],))
                        removed += 1
                self.conn.commit()
            except sqlite3.Error:
                pass
        return removed

    @staticmethod
    def _history_row(row: sqlite3.Row) -> HistoryEntry:
        return HistoryEntry(
            track_id=row["track_id"],
            path=row["path"],
            quality=row["quality"],
            downloaded_at=row["downloaded_at"],
            size=row["size"],
            title=row["title"],
            artist=row["artist"],
            album=row["album"],
            duration_ms=row["duration_ms"],
            cover_uri=row["cover_uri"],
        )

    # ------------------------------------------------------------------ stats
    def stats(self) -> dict[str, int]:
        with self._lock:
            try:
                meta = self.conn.execute(
                    "SELECT COUNT(*) AS c, COALESCE(SUM(bytes), 0) AS s FROM meta_cache"
                ).fetchone()
                downloads = self.conn.execute(
                    "SELECT COUNT(*) AS c, COALESCE(SUM(size), 0) AS s FROM downloads"
                ).fetchone()
                return {
                    "meta_count": int(meta["c"]),
                    "meta_bytes": int(meta["s"]),
                    "downloads_count": int(downloads["c"]),
                    "downloads_bytes": int(downloads["s"]),
                }
            except sqlite3.Error:
                return {"meta_count": 0, "meta_bytes": 0, "downloads_count": 0, "downloads_bytes": 0}

    def downloaded_bytes_for(self, track_ids: Iterable[str]) -> dict[str, int]:
        ids = list(track_ids)
        if not ids:
            return {}
        out: dict[str, int] = {}
        with self._lock:
            try:
                for start in range(0, len(ids), 500):
                    chunk = ids[start : start + 500]
                    placeholders = ",".join("?" for _ in chunk)
                    rows = self.conn.execute(
                        f"SELECT track_id, size FROM downloads WHERE track_id IN ({placeholders})", chunk
                    ).fetchall()
                    for row in rows:
                        out[row["track_id"]] = row["size"]
            except sqlite3.Error:
                pass
        return out
