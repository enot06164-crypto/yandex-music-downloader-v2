"""Настройки приложения: JSON в ~/.config/ymdownloader/config.json."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

from . import paths

log = logging.getLogger(__name__)

QUALITY_VALUES = ("mp3_192", "mp3_320", "flac")
QUALITY_LABELS = {
    "mp3_192": "MP3 · 192 кбит/с",
    "mp3_320": "MP3 · 320 кбит/с",
    "flac": "FLAC · lossless (нужен Плюс)",
}
THEME_VALUES = ("dark", "light")
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")

DEFAULT_TEMPLATE = "{artist}/{album}/{num:02} - {title}"
MAX_RECENT_SEARCHES = 10


@dataclass(slots=True)
class Config:
    download_dir: str = str(paths.DOWNLOAD_DIR)
    path_template: str = DEFAULT_TEMPLATE
    quality: str = "mp3_320"
    parallel: int = 4
    skip_existing: bool = True
    embed_tags: bool = True
    save_cover: bool = True
    save_lyrics: bool = True
    theme: str = "dark"
    cache_size_mb: int = 256
    cache_ttl_hours: int = 24
    log_level: str = "INFO"
    recent_searches: list[str] = field(default_factory=list)

    # ------------------------------------------------------------------ validation
    def normalize(self) -> "Config":
        """Приводит значения к допустимым; не бросает исключений."""
        raw_dir = str(self.download_dir or "").strip()
        self.download_dir = str(Path(raw_dir).expanduser()) if raw_dir else str(paths.DOWNLOAD_DIR)
        self.path_template = (self.path_template or "").strip() or DEFAULT_TEMPLATE
        if self.quality not in QUALITY_VALUES:
            self.quality = "mp3_320"
        try:
            self.parallel = max(1, min(8, int(self.parallel)))
        except (TypeError, ValueError):
            self.parallel = 4
        self.skip_existing = bool(self.skip_existing)
        self.embed_tags = bool(self.embed_tags)
        self.save_cover = bool(self.save_cover)
        self.save_lyrics = bool(self.save_lyrics)
        if self.theme not in THEME_VALUES:
            self.theme = "dark"
        try:
            self.cache_size_mb = max(32, min(8192, int(self.cache_size_mb)))
        except (TypeError, ValueError):
            self.cache_size_mb = 256
        try:
            self.cache_ttl_hours = max(0, min(24 * 30, int(self.cache_ttl_hours)))
        except (TypeError, ValueError):
            self.cache_ttl_hours = 24
        if self.log_level not in LOG_LEVELS:
            self.log_level = "INFO"
        if not isinstance(self.recent_searches, list):
            self.recent_searches = []
        seen: set[str] = set()
        cleaned: list[str] = []
        for q in self.recent_searches:
            if not isinstance(q, str):
                continue
            q = q.strip()
            if q and q.casefold() not in seen:
                seen.add(q.casefold())
                cleaned.append(q)
            if len(cleaned) >= MAX_RECENT_SEARCHES:
                break
        self.recent_searches = cleaned
        return self

    @property
    def download_path(self) -> Path:
        return Path(self.download_dir).expanduser()

    @property
    def cache_ttl_seconds(self) -> int:
        return int(self.cache_ttl_hours) * 3600

    @property
    def cache_max_bytes(self) -> int:
        return int(self.cache_size_mb) * 1024 * 1024

    def add_recent_search(self, query: str) -> None:
        query = (query or "").strip()
        if not query:
            return
        self.recent_searches = [query] + [
            q for q in self.recent_searches if q.casefold() != query.casefold()
        ]
        del self.recent_searches[MAX_RECENT_SEARCHES:]
        self.save()

    # ------------------------------------------------------------------ persistence
    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        path = path or paths.CONFIG_FILE
        data: dict[str, Any] = {}
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    data = raw
            except (OSError, ValueError) as exc:
                log.warning("Не удалось прочитать конфиг %s: %s", path, exc)
        allowed = {f.name for f in fields(cls)}
        cfg = cls(**{k: v for k, v in data.items() if k in allowed})
        return cfg.normalize()

    def save(self, path: Path | None = None) -> None:
        path = path or paths.CONFIG_FILE
        self.normalize()
        payload = json.dumps(asdict(self), ensure_ascii=False, indent=2)
        try:
            paths.atomic_write_text(path, payload + "\n")
        except OSError as exc:
            log.error("Не удалось сохранить конфиг %s: %s", path, exc)
            raise

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
