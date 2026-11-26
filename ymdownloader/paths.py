"""Пути приложения (XDG через platformdirs)."""

from __future__ import annotations

import os
import time
from pathlib import Path

from platformdirs import PlatformDirs

APP_NAME = "ymdownloader"
APP_DISPLAY_NAME = "YM Downloader"

_dirs = PlatformDirs(APP_NAME, APP_NAME, ensure_exists=False)


def _music_default() -> Path:
    try:
        return Path(PlatformDirs().user_music_dir)
    except Exception:  # pragma: no cover - extremely exotic systems
        return Path.home() / "Music"


CONFIG_DIR: Path = Path(_dirs.user_config_dir)
DATA_DIR: Path = Path(_dirs.user_data_dir)
LOG_DIR: Path = Path(_dirs.user_log_dir)
COVER_DIR: Path = DATA_DIR / "covers"
DOWNLOAD_DIR: Path = _music_default() / "YMDownloader"

CONFIG_FILE: Path = CONFIG_DIR / "config.json"
TOKEN_FILE: Path = CONFIG_DIR / "token.json"
DB_FILE: Path = DATA_DIR / "db.sqlite"
LOG_FILE: Path = LOG_DIR / "ymdownloader.log"

CONFIG_DIR_MODE = 0o700
TOKEN_FILE_MODE = 0o600


def ensure_dirs() -> None:
    """Создаёт рабочие каталоги приложения."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    COVER_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(CONFIG_DIR, CONFIG_DIR_MODE)
    except OSError:
        pass


def atomic_write_text(path: Path, text: str, *, mode: int | None = None) -> None:
    """Атомарно пишет текст в файл (tmp + os.replace), при необходимости с правами.

    Имя временного файла уникально для каждого вызова: фиксированное
    ``.tmp-{pid}`` ломало параллельных писателей одного файла (два потока
    одновременно сохраняли конфигурацию или обложку — второй перезаписывал
    tmp первого, и один из них получал укороченный файл).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{time.monotonic_ns():x}")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    if mode is not None:
        try:
            os.chmod(tmp, mode)
        except OSError:
            pass
    os.replace(tmp, path)
    if mode is not None:
        try:
            os.chmod(path, mode)
        except OSError:
            pass


def short_path(path: Path | str, max_len: int = 60) -> str:
    """Сокращает путь для показа в UI."""
    text = str(path)
    if len(text) <= max_len:
        return text
    return "…" + text[-(max_len - 1) :]
