"""SQLite-кэш метаданных и история загрузок."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path

import pytest

from ymdownloader.cache import Cache
from ymdownloader.models import TrackData


@pytest.fixture
def cache(tmp_path: Path) -> Cache:
    store = Cache(tmp_path / "db.sqlite", max_bytes=64 * 1024 * 1024)
    yield store
    store.close()


def test_meta_roundtrip(cache: Cache) -> None:
    cache.meta_put("album:1", "album", {"title": "Альбом", "tracks": [1, 2, 3]})
    assert cache.meta_get("album:1", 3600) == {"title": "Альбом", "tracks": [1, 2, 3]}
    assert cache.meta_get("missing", 3600) is None
    assert cache.meta_keys("album:") == ["album:1"]
    assert cache.meta_keys(kind="album") == ["album:1"]
    assert cache.meta_keys(kind="playlist") == []


def test_meta_ttl_and_stale(cache: Cache) -> None:
    cache.meta_put("search:джаз", "search", {"tracks": []})
    old = time.time() - 7200
    with cache._lock, cache.conn:
        cache.conn.execute("UPDATE meta_cache SET created_at = ? WHERE key = ?", (old, "search:джаз"))

    assert cache.meta_get("search:джаз", 3600) is None
    assert cache.meta_get_stale("search:джаз") == {"tracks": []}
    assert cache.meta_get("search:джаз") == {"tracks": []}
    assert cache.meta_get("search:джаз", 0) == {"tracks": []}


def test_meta_delete_clear_and_stats(cache: Cache) -> None:
    cache.meta_put("a", "album", {"x": 1})
    cache.meta_put("b", "playlist", {"x": 2})
    stats = cache.stats()
    assert stats["meta_count"] == 2
    assert stats["meta_bytes"] > 0

    cache.meta_delete("a")
    assert cache.meta_get("a") is None

    cache.meta_clear("playlist")
    assert cache.meta_get("b") is None
    assert cache.meta_get("a") is None


def test_prune_removes_oldest(cache: Cache) -> None:
    now = time.time()
    with cache._lock, cache.conn:
        for index in range(3):
            cache.conn.execute(
                "INSERT INTO meta_cache(key, kind, payload, created_at, accessed_at, bytes) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (f"k{index}", "test", "{}", now, now + index, 20 * 1024 * 1024),
            )
    removed = cache.prune(32 * 1024 * 1024)
    assert removed == 2
    assert cache.meta_keys() == ["k2"]


def test_history_roundtrip_and_update(cache: Cache, tmp_path: Path, track: TrackData) -> None:
    file1 = tmp_path / "one.mp3"
    file1.write_bytes(b"x" * 10)
    cache.history_add(track, file1, "MP3 · 320 кбит/с", 10)

    entry = cache.history_get(track.id)
    assert entry is not None
    assert entry.path == str(file1)
    assert entry.quality == "MP3 · 320 кбит/с"
    assert entry.size == 10
    assert entry.title == track.title
    assert entry.exists
    assert cache.history_ids() == {track.id}
    assert cache.history_quality_map() == {track.id: "MP3 · 320 кбит/с"}
    assert cache.history_all()[0].track_id == track.id
    assert cache.downloaded_bytes_for([track.id, "other"]) == {track.id: 10}

    file2 = tmp_path / "two.flac"
    file2.write_bytes(b"y" * 30)
    cache.history_add(track, file2, "FLAC · lossless", 30)
    entry = cache.history_get(track.id)
    assert entry is not None
    assert entry.path == str(file2)
    assert entry.size == 30
    assert len(cache.history_all()) == 1
    assert cache.stats()["downloads_bytes"] == 30


def test_history_quality_map_can_ignore_missing_files(
    cache: Cache, tmp_path: Path, track: TrackData
) -> None:
    existing = tmp_path / "ok.mp3"
    existing.write_bytes(b"1")
    cache.history_add(track, existing, "MP3", 1)
    other = TrackData(id="999", title="Пропавший")
    cache.history_add(other, tmp_path / "gone.mp3", "FLAC", 2)

    assert cache.history_quality_map() == {track.id: "MP3", other.id: "FLAC"}
    assert cache.history_quality_map(existing_only=True) == {track.id: "MP3"}


def test_history_cleanup_missing(cache: Cache, tmp_path: Path, track: TrackData) -> None:
    existing = tmp_path / "ok.mp3"
    existing.write_bytes(b"1")
    missing = tmp_path / "gone.mp3"
    cache.history_add(track, existing, "MP3", 1)
    other = TrackData(id="999", title="Другой")
    cache.history_add(other, missing, "MP3", 2)

    assert cache.cleanup_missing_files() == 1
    assert cache.history_get(track.id) is not None
    assert cache.history_get(other.id) is None


def test_history_clear(cache: Cache, tmp_path: Path, track: TrackData) -> None:
    cache.history_add(track, tmp_path / "x.mp3", "MP3", 1)
    cache.history_clear()
    assert cache.history_ids() == set()
    assert cache.history_all() == []


def test_corrupt_database_is_recreated(tmp_path: Path) -> None:
    db = tmp_path / "db.sqlite"
    db.write_bytes(b"not a sqlite database at all")
    store = Cache(db)
    try:
        assert store.meta_get("x") is None
        backups = list(tmp_path.glob("db.sqlite.corrupt-*"))
        assert backups
    finally:
        store.close()
