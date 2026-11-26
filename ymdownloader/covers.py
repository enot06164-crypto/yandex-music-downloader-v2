"""Дисковый кэш обложек (без зависимости от Qt)."""

from __future__ import annotations

import hashlib
import logging
import os
import time
from pathlib import Path

log = logging.getLogger(__name__)


def sniff_image_mime(data: bytes) -> tuple[str, str]:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if data.startswith(b"GIF87a") or data.startswith(b"GIF89a"):
        return "image/gif", ".gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp", ".webp"
    return "image/jpeg", ".jpg"


class CoverStore:
    """Файловый кэш обложек с LRU-очисткой."""

    def __init__(self, directory: str | Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def key(uri: str, size: str = "200x200") -> str:
        return hashlib.sha1(f"{size}|{uri}".encode("utf-8")).hexdigest()

    def path_for(self, uri: str, size: str = "200x200") -> Path:
        return self.directory / f"{self.key(uri, size)}.img"

    def read(self, uri: str, size: str = "200x200") -> bytes | None:
        path = self.path_for(uri, size)
        try:
            data = path.read_bytes()
            os.utime(path, None)
            return data if data else None
        except OSError:
            return None

    def write(self, uri: str, data: bytes, size: str = "200x200") -> Path | None:
        if not data:
            return None
        path = self.path_for(uri, size)
        tmp = path.with_suffix(f".tmp-{os.getpid()}")
        try:
            tmp.write_bytes(data)
            os.replace(tmp, path)
            return path
        except OSError as exc:
            log.warning("Не удалось сохранить обложку: %s", exc)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return None

    def has(self, uri: str, size: str = "200x200") -> bool:
        return self.path_for(uri, size).exists()

    def prune(self, max_bytes: int) -> int:
        """Удаляет старые обложки, пока каталог не станет меньше 90% лимита."""
        files: list[tuple[float, int, Path]] = []
        total = 0
        try:
            for path in self.directory.iterdir():
                if not path.is_file():
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                files.append((stat.st_mtime, stat.st_size, path))
                total += stat.st_size
        except OSError:
            return 0
        target = int(max_bytes * 0.9)
        if total <= target:
            return 0
        files.sort(key=lambda item: item[0])
        removed = 0
        for _, size, path in files:
            if total <= target:
                break
            try:
                path.unlink()
                total -= size
                removed += 1
            except OSError:
                continue
        if removed:
            log.debug("Кэш обложек очищен: удалено %d файлов", removed)
        return removed

    def clear(self) -> None:
        try:
            for path in self.directory.iterdir():
                if path.is_file():
                    path.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("Не удалось очистить кэш обложек: %s", exc)

    def stats(self) -> tuple[int, int]:
        count = 0
        total = 0
        try:
            for path in self.directory.iterdir():
                if path.is_file():
                    count += 1
                    total += path.stat().st_size
        except OSError:
            pass
        return count, total

    def touch(self, uri: str, size: str = "200x200") -> None:
        try:
            os.utime(self.path_for(uri, size), None)
        except OSError:
            pass
