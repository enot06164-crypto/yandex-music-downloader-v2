"""Шаблон пути, санитизация имён файлов."""

from __future__ import annotations

import re
import string
import unicodedata
from pathlib import Path
from typing import Any

from .errors import TemplateError
from .models import TrackData

DEFAULT_TEMPLATE = "{artist}/{album}/{num:02} - {title}"
MAX_COMPONENT_CHARS = 140

_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_WHITESPACE = re.compile(r"\s+")
_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

_TRACK_FIELDS = {
    "artist",
    "album_artist",
    "album",
    "title",
    "num",
    "disc",
    "year",
    "genre",
    "isrc",
    "track_id",
    "quality",
}


def _truncate_utf8(text: str, max_bytes: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text
    return raw[:max_bytes].decode("utf-8", errors="ignore").rstrip()


def sanitize_component(value: Any, *, max_chars: int = MAX_COMPONENT_CHARS) -> str:
    """Безопасное имя папки/файла: без /, управляющих символов и хвостовых точек."""
    text = unicodedata.normalize("NFC", str(value if value is not None else ""))
    text = _FORBIDDEN.sub("_", text)
    text = _WHITESPACE.sub(" ", text).strip()
    text = text.strip(" .")
    text = _truncate_utf8(text, max_chars * 4)[:max_chars].rstrip(" .")
    if not text:
        text = "_"
    stem = text.split(".")[0].upper()
    if stem in _RESERVED:
        text = "_" + text
    return text


def _values_for(track: TrackData, quality: str = "") -> dict[str, Any]:
    return {
        "artist": track.artists or "Неизвестный исполнитель",
        "album_artist": track.album_artist or track.artists or "Неизвестный исполнитель",
        "album": track.album or "Без альбома",
        "title": track.title or "Без названия",
        "num": int(track.num or 0),
        "disc": int(track.disc or 0),
        "year": track.year or "",
        "genre": track.genre or "",
        "isrc": track.isrc or "",
        "track_id": track.id,
        "quality": quality,
    }


def _check_fields(template: str) -> None:
    formatter = string.Formatter()
    try:
        parsed = list(formatter.parse(template))
    except ValueError as exc:
        raise TemplateError(f"Шаблон пути некорректен: {exc}") from exc
    for _, field_name, format_spec, _ in parsed:
        if field_name is None:
            continue
        root = re.split(r"[.\[]", field_name, maxsplit=1)[0]
        if root and root not in _TRACK_FIELDS:
            raise TemplateError(
                f"Неизвестное поле «{root}». Доступны: {', '.join(sorted(_TRACK_FIELDS))}."
            )
        if "{" in format_spec or "}" in format_spec:
            raise TemplateError("Вложенные поля в формате не поддерживаются.")


def _format_template(template: str, values: dict[str, Any]) -> list[str]:
    formatter = string.Formatter()
    raw_segments = [seg for seg in template.replace("\\", "/").split("/") if seg.strip()]
    if not raw_segments:
        raise TemplateError("Шаблон пути пуст.")
    result: list[str] = []
    for segment in raw_segments:
        try:
            rendered = formatter.vformat(segment, (), values)
        except (KeyError, IndexError, ValueError, AttributeError) as exc:
            raise TemplateError(f"Не удалось применить шаблон пути: {exc}") from exc
        cleaned = sanitize_component(rendered)
        if cleaned not in ("", "_"):
            result.append(cleaned)
    if not result:
        raise TemplateError("Шаблон пути не дал ни одного имени файла.")
    return result


def render_path(template: str, track: TrackData, extension: str, base_dir: str | Path) -> Path:
    """Строит абсолютный путь по шаблону. Бросает TemplateError."""
    template = (template or DEFAULT_TEMPLATE).strip()
    _check_fields(template)
    values = _values_for(track)
    segments = _format_template(template, values)
    ext = extension if extension.startswith(".") else f".{extension}"
    last = segments[-1]
    if last.lower().endswith(ext.lower()):
        last = last[: -len(ext)]
    segments[-1] = sanitize_component(last + ext)
    base = Path(base_dir).expanduser().resolve()
    target = base.joinpath(*segments)
    try:
        target.relative_to(base)
    except ValueError as exc:  # защита от выхода за пределы папки загрузок
        raise TemplateError("Шаблон пути пытается выйти за пределы папки загрузок.") from exc
    return target


def preview_path(template: str, track: TrackData | None = None, extension: str = ".mp3") -> str:
    if track is None:
        track = TrackData(
            id="12345678",
            title="Название трека",
            artists="Исполнитель",
            album="Альбом",
            album_artist="Исполнитель",
            num=3,
            disc=1,
            year=2024,
            genre="Pop",
        )
    try:
        return str(render_path(template, track, extension, Path.home() / "Музыка"))
    except TemplateError as exc:
        return f"Ошибка: {exc}"


def validate_template(template: str) -> tuple[bool, str]:
    if not (template or "").strip():
        return False, "Шаблон не может быть пустым."
    try:
        _check_fields(template)
        render_path(template, TrackData(id="1", title="Проверка", artists="Артист", album="Альбом"), ".mp3", Path.home())
    except TemplateError as exc:
        return False, exc.message
    return True, ""
