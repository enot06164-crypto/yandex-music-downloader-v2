"""Теги, обложки и тексты: реальные MP3/FLAC, сгенерированные ffmpeg."""

from __future__ import annotations

import base64
import shutil
import subprocess
from pathlib import Path

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3

from ymdownloader.models import TrackData
from ymdownloader.tagging import (
    embed_tags,
    has_timecodes,
    read_tags,
    write_cover_file,
    write_lyrics_file,
)

_FFMPEG = shutil.which("ffmpeg")
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)
_JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64

pytestmark = pytest.mark.skipif(_FFMPEG is None, reason="нужен ffmpeg")

_LYRICS_LRC = "[00:00.00]Первая строка\n[00:05.50]Вторая строка"
_LYRICS_TXT = "Первая строка\nВторая строка"


def _make_audio(path: Path) -> Path:
    if path.suffix == ".mp3":
        codec = ["-c:a", "libmp3lame", "-b:a", "128k"]
    else:
        codec = ["-c:a", "flac"]
    subprocess.run(
        [
            _FFMPEG,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=1",
            *codec,
            str(path),
        ],
        check=True,
        timeout=30,
    )
    assert path.exists() and path.stat().st_size > 0
    return path


@pytest.fixture
def audio_track() -> TrackData:
    return TrackData(
        id="42",
        title="Проверочный трек",
        artists="Исполнитель Один, Исполнитель Два",
        album="Проверочный альбом",
        album_artist="Исполнитель Один",
        num=3,
        track_total=12,
        disc=1,
        disc_total=2,
        year=2024,
        genre="Rock",
        isrc="RUTEST0000042",
        kind="episode",
        lyrics_available=True,
        description="Описание выпуска",
        explicit=True,
    )


def test_timecodes() -> None:
    assert has_timecodes(_LYRICS_LRC)
    assert has_timecodes("[1:02]x")
    assert not has_timecodes(_LYRICS_TXT)
    assert not has_timecodes("")


def test_lyrics_file_extension(tmp_path: Path) -> None:
    audio = tmp_path / "song.mp3"
    lrc = write_lyrics_file(audio, _LYRICS_LRC)
    assert lrc == tmp_path / "song.lrc"
    assert lrc.read_text(encoding="utf-8") == _LYRICS_LRC

    txt = write_lyrics_file(audio, _LYRICS_TXT)
    assert txt == tmp_path / "song.txt"
    assert write_lyrics_file(audio, "") is None


def test_cover_file_by_mime(tmp_path: Path) -> None:
    png = write_cover_file(tmp_path, _PNG)
    assert png is not None and png.name == "cover.png"
    assert png.read_bytes() == _PNG

    jpg = write_cover_file(tmp_path, _JPEG)
    assert jpg is not None and jpg.name == "cover.jpg"
    assert write_cover_file(tmp_path, b"") is None


def test_embed_mp3(tmp_path: Path, audio_track: TrackData) -> None:
    path = _make_audio(tmp_path / "track.mp3")
    assert embed_tags(path, audio_track, lyrics=_LYRICS_LRC, cover=_PNG)

    tags = ID3(path)
    assert str(tags["TIT2"]) == "Проверочный трек"
    assert str(tags["TALB"]) == "Проверочный альбом"
    assert tags["TPE1"].text[0].split("/") == ["Исполнитель Один", "Исполнитель Два"]
    assert tags["TPE2"].text == ["Исполнитель Один"]
    assert tags["TRCK"].text == ["3/12"]
    assert tags["TPOS"].text == ["1/2"]
    assert str(tags["TDRC"].text[0]) == "2024"
    assert tags["TCON"].text == ["Rock"]
    assert tags["TSRC"].text == ["RUTEST0000042"]
    lyrics = tags.getall("USLT")
    assert len(lyrics) == 1 and lyrics[0].text == _LYRICS_LRC
    pictures = tags.getall("APIC")
    assert len(pictures) == 1
    assert pictures[0].mime == "image/png"
    assert pictures[0].data == _PNG
    assert tags.getall("TXXX:TYPE")[0].text == ["episode"]
    assert tags.getall("TXXX:DESCRIPTION")[0].text == ["Описание выпуска"]
    assert tags.getall("TXXX:EXPLICIT")[0].text == ["1"]

    easy = read_tags(path)
    assert easy["title"] == "Проверочный трек"
    assert "Исполнитель Один" in easy["artist"]
    assert "Исполнитель Два" in easy["artist"]


def test_embed_flac(tmp_path: Path, audio_track: TrackData) -> None:
    path = _make_audio(tmp_path / "track.flac")
    assert embed_tags(path, audio_track, lyrics=_LYRICS_TXT, cover=_JPEG)

    audio = FLAC(path)
    assert audio["title"] == ["Проверочный трек"]
    assert audio["artist"] == ["Исполнитель Один", "Исполнитель Два"]
    assert audio["albumartist"] == ["Исполнитель Один"]
    assert audio["tracknumber"] == ["3"]
    assert audio["tracktotal"] == ["12"]
    assert audio["discnumber"] == ["1"]
    assert audio["disctotal"] == ["2"]
    assert audio["date"] == ["2024"]
    assert audio["genre"] == ["Rock"]
    assert audio["isrc"] == ["RUTEST0000042"]
    assert audio["lyrics"] == [_LYRICS_TXT]
    assert audio["description"] == ["Описание выпуска"]
    assert audio["explicit"] == ["1"]
    assert len(audio.pictures) == 1
    assert audio.pictures[0].mime == "image/jpeg"
    assert audio.pictures[0].data == _JPEG


def test_embed_mp3_detected_by_content_not_extension(
    tmp_path: Path, audio_track: TrackData
) -> None:
    """MP3 с расширением .flac всё равно получает ID3-теги и обложку."""
    source = _make_audio(tmp_path / "track.mp3")
    path = source.rename(tmp_path / "track.flac")

    assert embed_tags(path, audio_track, lyrics=_LYRICS_LRC, cover=_PNG)

    tags = ID3(path)
    assert str(tags["TIT2"]) == "Проверочный трек"
    pictures = tags.getall("APIC")
    assert len(pictures) == 1
    assert pictures[0].data == _PNG


def test_embed_unknown_format_returns_false(tmp_path: Path, audio_track: TrackData) -> None:
    path = tmp_path / "track.ogg"
    path.write_bytes(b"not audio")
    assert embed_tags(path, audio_track) is False
