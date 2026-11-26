"""Запись тегов, обложек и текстов через mutagen."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from mutagen.flac import FLAC, Picture
from mutagen.id3 import (
    APIC,
    ID3,
    TALB,
    TCON,
    TDRC,
    TIT2,
    TPE1,
    TPE2,
    TPOS,
    TRCK,
    TSRC,
    TXXX,
    USLT,
)

from .covers import sniff_image_mime
from .models import TrackData

log = logging.getLogger(__name__)

_TIME_CODE = re.compile(r"^\s*\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?\]", re.MULTILINE)

_AUDIO_EXTENSIONS = {
    "mp3": ".mp3",
    "flac": ".flac",
    "mp4": ".m4a",
    "aac": ".aac",
    "ogg": ".ogg",
    "wav": ".wav",
}


def sniff_audio_format(header: bytes) -> str | None:
    """Определяет формат по первым байтам файла.

    Нужен на случай, когда API обещает FLAC, а по ссылке приходит MP3:
    расширение и теггер должны следовать реальному содержимому.
    """
    if header.startswith(b"fLaC"):
        return "flac"
    if header.startswith(b"ID3"):
        return "mp3"
    if len(header) >= 8 and header[4:8] == b"ftyp":
        return "mp4"
    if header.startswith(b"OggS"):
        return "ogg"
    if header.startswith(b"RIFF") and header[8:12] == b"WAVE":
        return "wav"
    if len(header) >= 2 and header[0] == 0xFF and (header[1] & 0xE0) == 0xE0:
        # MPEG frame sync: layer 00 — ADTS (AAC), иначе MPEG audio (MP3).
        layer = (header[1] >> 1) & 0x03
        return "aac" if layer == 0 else "mp3"
    return None


def sniff_audio_file(path: str | Path) -> str | None:
    try:
        with open(path, "rb") as fh:
            return sniff_audio_format(fh.read(16))
    except OSError:
        return None


def audio_extension(audio_format: str | None) -> str | None:
    return _AUDIO_EXTENSIONS.get(audio_format or "")


def has_timecodes(text: str) -> bool:
    return bool(_TIME_CODE.search(text or ""))


def write_lyrics_file(audio_path: str | Path, text: str) -> Path | None:
    """Пишет .lrc при наличии таймкодов, иначе .txt. Возвращает путь."""
    if not text or not text.strip():
        return None
    audio = Path(audio_path)
    suffix = ".lrc" if has_timecodes(text) else ".txt"
    target = audio.with_suffix(suffix)
    try:
        target.write_text(text, encoding="utf-8")
        return target
    except OSError as exc:
        log.warning("Не удалось записать текст %s: %s", target, exc)
        return None


def write_cover_file(album_dir: str | Path, data: bytes) -> Path | None:
    if not data:
        return None
    _, ext = sniff_image_mime(data)
    target = Path(album_dir) / f"cover{ext}"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target
    except OSError as exc:
        log.warning("Не удалось записать обложку %s: %s", target, exc)
        return None


def _track_number(value: int, total: int = 0) -> str:
    if value and total:
        return f"{value}/{total}"
    return str(value) if value else ""


def _embed_mp3(path: Path, track: TrackData, lyrics: str, cover: bytes | None) -> None:
    tags = ID3()
    tags.add(TIT2(encoding=3, text=track.title))
    if track.artists:
        tags.add(TPE1(encoding=3, text=[a.strip() for a in track.artists.split(",") if a.strip()]))
    if track.album:
        tags.add(TALB(encoding=3, text=track.album))
    if track.album_artist and track.album_artist != track.artists:
        tags.add(TPE2(encoding=3, text=track.album_artist))
    number = _track_number(track.num, track.track_total)
    if number:
        tags.add(TRCK(encoding=3, text=number))
    disc = _track_number(track.disc, track.disc_total)
    if disc:
        tags.add(TPOS(encoding=3, text=disc))
    if track.year:
        tags.add(TDRC(encoding=3, text=str(track.year)))
    if track.genre:
        tags.add(TCON(encoding=3, text=track.genre))
    if track.isrc:
        tags.add(TSRC(encoding=3, text=track.isrc))
    if track.kind != "track":
        tags.add(TXXX(encoding=3, desc="TYPE", text=[track.kind]))
    if track.description:
        tags.add(TXXX(encoding=3, desc="DESCRIPTION", text=[track.description]))
    if track.explicit:
        tags.add(TXXX(encoding=3, desc="EXPLICIT", text=["1"]))
    if lyrics:
        tags.add(USLT(encoding=3, lang="rus", desc="", text=lyrics))
    if cover:
        mime, _ = sniff_image_mime(cover)
        tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=cover))
    tags.save(str(path), v2_version=3)


def _embed_flac(path: Path, track: TrackData, lyrics: str, cover: bytes | None) -> None:
    audio = FLAC(str(path))
    audio["title"] = track.title
    if track.artists:
        audio["artist"] = [a.strip() for a in track.artists.split(",") if a.strip()]
    if track.album:
        audio["album"] = track.album
    if track.album_artist:
        audio["albumartist"] = track.album_artist
    if track.num:
        audio["tracknumber"] = str(track.num)
    if track.track_total:
        audio["tracktotal"] = str(track.track_total)
    if track.disc:
        audio["discnumber"] = str(track.disc)
    if track.disc_total:
        audio["disctotal"] = str(track.disc_total)
    if track.year:
        audio["date"] = str(track.year)
    if track.genre:
        audio["genre"] = track.genre
    if track.isrc:
        audio["isrc"] = track.isrc
    if track.kind != "track":
        audio["media_type"] = track.kind
    if track.description:
        audio["description"] = track.description
    if track.explicit:
        audio["explicit"] = "1"
    if lyrics:
        audio["lyrics"] = lyrics
    if cover:
        audio.clear_pictures()
        mime, _ = sniff_image_mime(cover)
        picture = Picture()
        picture.type = 3
        picture.mime = mime
        picture.desc = "Cover"
        picture.data = cover
        audio.add_picture(picture)
    audio.save()


def embed_tags(path: str | Path, track: TrackData, *, lyrics: str = "", cover: bytes | None = None) -> bool:
    """Проставляет теги. Не бросает исключений — загрузка важнее тегов."""
    target = Path(path)
    try:
        # Формат определяем по содержимому: API иногда отдаёт MP3 под видом FLAC.
        audio_format = sniff_audio_file(target)
        if audio_format is None:
            audio_format = {".mp3": "mp3", ".flac": "flac"}.get(target.suffix.lower())
        if audio_format == "mp3":
            _embed_mp3(target, track, lyrics, cover)
        elif audio_format == "flac":
            _embed_flac(target, track, lyrics, cover)
        else:
            log.info("Теги для формата %s не поддерживаются", audio_format or target.suffix)
            return False
        return True
    except Exception as exc:  # mutagen бывает непредсказуем на битых файлах
        log.warning("Не удалось записать теги в %s: %s", target, exc)
        return False


def read_tags(path: str | Path) -> dict[str, str]:
    """Небольшой помощник для тестов/диагностики."""
    from mutagen import File

    audio = File(str(path), easy=True)
    if audio is None:
        return {}
    result: dict[str, str] = {}
    for key, value in audio.items():
        if isinstance(value, list):
            result[key] = "; ".join(str(v) for v in value)
        else:
            result[key] = str(value)
    return result
