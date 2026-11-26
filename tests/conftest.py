"""Общие настройки тестов: изолированные XDG-каталоги и offscreen Qt."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

# Эти переменные должны быть выставлены до импорта ymdownloader.paths.
_SESSION_ROOT = Path(tempfile.mkdtemp(prefix="ymdownloader-tests-"))
os.environ.setdefault("XDG_CONFIG_HOME", str(_SESSION_ROOT / "config"))
os.environ.setdefault("XDG_DATA_HOME", str(_SESSION_ROOT / "data"))
os.environ.setdefault("XDG_STATE_HOME", str(_SESSION_ROOT / "state"))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_LOGGING_RULES", "qt.qpa.*=false")

import pytest

from ymdownloader.config import Config
from ymdownloader.models import TrackData


@pytest.fixture
def config(tmp_path: Path) -> Config:
    return Config(
        download_dir=str(tmp_path / "music"),
        path_template="{artist}/{album}/{num:02} - {title}",
        quality="mp3_320",
        parallel=2,
        embed_tags=False,
        save_cover=False,
        save_lyrics=False,
    ).normalize()


@pytest.fixture
def track() -> TrackData:
    return TrackData(
        id="123456",
        title="Тестовый трек",
        artists="Тестовый исполнитель",
        album="Тестовый альбом",
        album_artist="Тестовый исполнитель",
        duration_ms=185_000,
        year=2024,
        genre="Pop",
        isrc="RUTEST0000001",
        num=3,
        disc=1,
        track_total=12,
        disc_total=1,
    )
