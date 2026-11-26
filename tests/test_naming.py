"""Шаблон пути, санитизация и защита от выхода за папку загрузок."""

from __future__ import annotations

from pathlib import Path

import pytest

from ymdownloader.errors import TemplateError
from ymdownloader.models import TrackData
from ymdownloader.naming import (
    DEFAULT_TEMPLATE,
    MAX_COMPONENT_CHARS,
    preview_path,
    render_path,
    sanitize_component,
    validate_template,
)


def test_sanitize_component() -> None:
    assert sanitize_component("AC/DC") == "AC_DC"
    assert sanitize_component('a<b>c:d"e|f?g*h\\i') == 'a_b_c_d_e_f_g_h_i'
    assert sanitize_component("  много   пробелов  ") == "много пробелов"
    assert sanitize_component("...") == "_"
    assert sanitize_component("") == "_"
    assert sanitize_component("CON") == "_CON"
    assert sanitize_component("lpt1.old") == "_lpt1.old"
    assert len(sanitize_component("я" * 500)) == MAX_COMPONENT_CHARS
    assert not sanitize_component("x" * 200).endswith((" ", "."))
    assert sanitize_component("e\u0301") == "é"  # NFC


def test_render_default_template(tmp_path: Path, track: TrackData) -> None:
    path = render_path(DEFAULT_TEMPLATE, track, ".mp3", tmp_path)
    assert path == tmp_path / "Тестовый исполнитель" / "Тестовый альбом" / "03 - Тестовый трек.mp3"
    assert path.is_absolute()


def test_render_sanitizes_every_segment(tmp_path: Path, track: TrackData) -> None:
    track.artists = "AC/DC"
    track.album = "Альбом: deluxe?"
    track.title = "Трек <1>"
    path = render_path(DEFAULT_TEMPLATE, track, "mp3", tmp_path)
    assert path == tmp_path / "AC_DC" / "Альбом_ deluxe_" / "03 - Трек _1_.mp3"


def test_render_does_not_duplicate_extension(tmp_path: Path, track: TrackData) -> None:
    path = render_path("{title}.mp3", track, ".mp3", tmp_path)
    assert path.name == "Тестовый трек.mp3"


def test_render_custom_fields_and_format(tmp_path: Path, track: TrackData) -> None:
    path = render_path(
        "{album_artist}/{year}/{disc}-{num:03d} {title} [{quality}]", track, ".flac", tmp_path
    )
    assert path == tmp_path / "Тестовый исполнитель" / "2024" / "1-003 Тестовый трек [].flac"


def test_render_falls_back_for_empty_values(tmp_path: Path) -> None:
    track = TrackData(id="1", title="", artists="", album="")
    path = render_path(DEFAULT_TEMPLATE, track, ".mp3", tmp_path)
    assert path == tmp_path / "Неизвестный исполнитель" / "Без альбома" / "00 - Без названия.mp3"


def test_unknown_field_rejected(tmp_path: Path, track: TrackData) -> None:
    with pytest.raises(TemplateError, match="Неизвестное поле"):
        render_path("{artist}/{bpm}", track, ".mp3", tmp_path)
    ok, message = validate_template("{artist}/{bpm}")
    assert not ok
    assert "bpm" in message


def test_malformed_template_rejected(tmp_path: Path, track: TrackData) -> None:
    with pytest.raises(TemplateError):
        render_path("{artist", track, ".mp3", tmp_path)
    with pytest.raises(TemplateError):
        render_path("{title:{width}}", track, ".mp3", tmp_path)


def test_path_traversal_is_neutralized(tmp_path: Path, track: TrackData) -> None:
    path = render_path("../../{title}", track, ".mp3", tmp_path)
    assert path.parent == tmp_path
    assert path.name == "Тестовый трек.mp3"

    path = render_path("{title}/../../../etc/passwd", track, ".mp3", tmp_path)
    assert path.is_relative_to(tmp_path)


def test_absolute_looking_template_stays_inside(tmp_path: Path, track: TrackData) -> None:
    path = render_path("/etc/{title}", track, ".mp3", tmp_path)
    assert path == tmp_path / "etc" / "Тестовый трек.mp3"


def test_validate_template() -> None:
    assert validate_template(DEFAULT_TEMPLATE) == (True, "")
    ok, message = validate_template("   ")
    assert not ok
    assert "пуст" in message.lower()


def test_preview_path() -> None:
    text = preview_path(DEFAULT_TEMPLATE)
    assert text.endswith("03 - Название трека.mp3")
    assert "Ошибка" not in text
    assert preview_path("{bpm}") .startswith("Ошибка:")
