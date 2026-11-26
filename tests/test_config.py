"""Настройки: нормализация, сохранение и недавние запросы."""

from __future__ import annotations

import json
from pathlib import Path

from ymdownloader.config import Config, DEFAULT_TEMPLATE, MAX_RECENT_SEARCHES


def test_defaults_are_valid() -> None:
    cfg = Config().normalize()
    assert cfg.path_template == DEFAULT_TEMPLATE
    assert cfg.quality == "mp3_320"
    assert 1 <= cfg.parallel <= 8
    assert cfg.theme == "dark"


def test_normalize_invalid_values() -> None:
    cfg = Config(
        download_dir="",
        path_template="   ",
        quality="ogg",
        parallel=99,
        theme="solarized",
        cache_size_mb=1,
        cache_ttl_hours=-5,
        log_level="TRACE",
        recent_searches=["  Джаз ", "джаз", "", 42, "Рок"],
    ).normalize()

    assert cfg.path_template == DEFAULT_TEMPLATE
    assert cfg.quality == "mp3_320"
    assert cfg.parallel == 8
    assert cfg.theme == "dark"
    assert cfg.cache_size_mb == 32
    assert cfg.cache_ttl_hours == 0
    assert cfg.log_level == "INFO"
    assert cfg.recent_searches == ["Джаз", "Рок"]


def test_parallel_clamped_low() -> None:
    assert Config(parallel=0).normalize().parallel == 1
    assert Config(parallel="3").normalize().parallel == 3
    assert Config(parallel="abc").normalize().parallel == 4


def test_download_dir_expanduser() -> None:
    cfg = Config(download_dir="~/Музыка/Тест").normalize()
    assert "~" not in cfg.download_dir
    assert cfg.download_path.is_absolute()


def test_save_load_roundtrip(tmp_path: Path) -> None:
    path = tmp_path / "cfg" / "config.json"
    cfg = Config(
        download_dir=str(tmp_path / "music"),
        path_template="{album_artist}/{album}/{title}",
        quality="flac",
        parallel=3,
        skip_existing=False,
        theme="light",
        recent_searches=["Мельница"],
    )
    cfg.save(path)

    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["quality"] == "flac"

    loaded = Config.load(path)
    assert loaded.download_dir == cfg.download_dir
    assert loaded.path_template == cfg.path_template
    assert loaded.quality == "flac"
    assert loaded.parallel == 3
    assert loaded.skip_existing is False
    assert loaded.theme == "light"
    assert loaded.recent_searches == ["Мельница"]


def test_load_ignores_unknown_keys_and_broken_json(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text("не json", encoding="utf-8")
    assert Config.load(path).quality == "mp3_320"

    path.write_text(json.dumps({"quality": "flac", "unknown": 1}), encoding="utf-8")
    cfg = Config.load(path)
    assert cfg.quality == "flac"


def test_recent_searches_dedupe_and_limit(tmp_path: Path, monkeypatch) -> None:
    from ymdownloader import config as config_module

    monkeypatch.setattr(config_module.paths, "CONFIG_FILE", tmp_path / "config.json")
    cfg = Config()
    for index in range(MAX_RECENT_SEARCHES + 3):
        cfg.add_recent_search(f"запрос {index}")

    assert len(cfg.recent_searches) == MAX_RECENT_SEARCHES
    assert cfg.recent_searches[0] == f"запрос {MAX_RECENT_SEARCHES + 2}"

    cfg.add_recent_search(f"ЗАПРОС {MAX_RECENT_SEARCHES + 2}")
    assert len(cfg.recent_searches) == MAX_RECENT_SEARCHES
    assert cfg.recent_searches[0].lower() == f"запрос {MAX_RECENT_SEARCHES + 2}"
