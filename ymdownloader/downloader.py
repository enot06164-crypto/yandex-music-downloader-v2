"""Скачивание треков: выбор качества, Range-докачка, FLAC encraw, теги."""

from __future__ import annotations

import asyncio
import errno
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

import aiohttp

from .cache import Cache
from .config import Config
from .covers import CoverStore
from .errors import (
    AuthExpiredError,
    CancelledByUser,
    DownloadPermanentError,
    DownloadTransientError,
    NoPlusError,
    NoSpaceError,
    PausedByUser,
    RateLimitedError,
    UnavailableError,
    UserError,
    no_space_message,
    translate_api_error,
)
from .models import TrackData
from .naming import render_path
from .tagging import (
    audio_extension,
    embed_tags,
    sniff_audio_file,
    write_cover_file,
    write_lyrics_file,
)

log = logging.getLogger(__name__)

_CHUNK = 256 * 1024
_CONTENT_RANGE_RE = re.compile(r"bytes\s+(\d+)-(\d+)/(\d+|\*)", re.IGNORECASE)
_CONTENT_RANGE_UNSATISFIED_RE = re.compile(r"bytes\s+\*/(\d+)", re.IGNORECASE)


class Control(Protocol):
    def check(self) -> None:
        """Raise PausedByUser/CancelledByUser.""" 

    def is_cancelled(self) -> bool: ...


@dataclass(slots=True)
class QualityChoice:
    kind: str  # mp3 | flac
    codec: str
    bitrate: int
    extension: str
    label: str
    url: str
    encrypted: bool = False
    key: str | None = None
    preview: bool = False
    note: str = ""


@dataclass(slots=True)
class DownloadResult:
    status: str  # done | skipped | unavailable
    path: Path | None = None
    quality: str = ""
    size: int = 0
    note: str = ""
    preview: bool = False


_AUDIO_SUFFIXES = {".mp3", ".flac", ".m4a", ".aac", ".ogg", ".wav"}


def _mislabeled(path: Path) -> bool:
    """True, если содержимое файла не совпадает с его расширением.

    Старые версии могли сохранить MP3 как ``.flac``; такие файлы нельзя
    пропускать при повторной загрузке — их нужно перекачать.
    """
    suffix = path.suffix.lower()
    if suffix not in _AUDIO_SUFFIXES:
        return False
    actual = audio_extension(sniff_audio_file(path))
    return actual is not None and actual != suffix


def _apply_actual_format(quality: QualityChoice, audio_format: str) -> bool:
    """Приводит качество/расширение к формату, который реально пришёл.

    Яндекс может вернуть MP3 (иногда зашифрованный) на запрос lossless.
    Возвращает True, если расширение изменилось.
    """
    extension = audio_extension(audio_format)
    if not extension or extension == quality.extension:
        return False
    previous_kind = quality.kind
    quality.kind = audio_format
    quality.codec = audio_format
    quality.extension = extension
    quality.encrypted = False
    quality.key = None
    if audio_format == "flac":
        quality.label = "FLAC · lossless"
    elif audio_format == "mp3":
        # У FLAC-запроса битрейт обычно 0 или 1411 — для MP3 это бессмысленно.
        quality.bitrate = quality.bitrate if 0 < quality.bitrate <= 320 else 320
        quality.label = f"MP3 · {quality.bitrate} кбит/с"
        if quality.preview:
            quality.label += " (превью)"
        if previous_kind == "flac":
            note = "FLAC для этого трека недоступен — скачано MP3"
            quality.note = f"{quality.note}; {note}" if quality.note else note
    else:
        quality.label = audio_format.upper()
    return True


class Downloader:
    def __init__(
        self,
        api_provider: Callable[[], Any | None],
        config: Config,
        cache: Cache,
        cover_store: CoverStore,
    ):
        self.api_provider = api_provider
        self.config = config
        self.cache = cache
        self.cover_store = cover_store
        self._session: aiohttp.ClientSession | None = None
        self._session_lock = asyncio.Lock()

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()
        self._session = None

    def _inside_download_dir(self, path: Path) -> bool:
        """True, если путь находится внутри папки загрузки."""
        try:
            root = Path(self.config.download_dir).resolve()
            return root in path.resolve().parents
        except OSError:
            return False

    def _finish_files(
        self,
        cover_bytes: bytes | None,
        parent: Path,
        stale_path: Path | None,
        part: Path,
        dest: Path,
        track: TrackData,
        lyrics_text: str,
    ) -> None:
        """Финализация: обложка, теги, переименование .part и удаление старого файла."""
        if self.config.save_cover and cover_bytes:
            write_cover_file(parent, cover_bytes)
        if self.config.embed_tags:
            embed_tags(part, track, lyrics=lyrics_text, cover=cover_bytes)
        os.replace(part, dest)
        if stale_path is not None and stale_path != dest:
            # Удаляем только внутри каталога загрузок; внешние файлы не трогаем.
            if self._inside_download_dir(stale_path) and _mislabeled(stale_path):
                self._remove(stale_path)
                log.info("Удалён старый файл с неверным расширением: %s", stale_path)
        if self.config.save_lyrics and (lyrics_text or track.description):
            write_lyrics_file(dest, lyrics_text or track.description)

    async def _get_session(self) -> aiohttp.ClientSession:
        async with self._session_lock:
            if self._session is None or self._session.closed:
                timeout = aiohttp.ClientTimeout(total=None, connect=30, sock_read=90)
                self._session = aiohttp.ClientSession(
                    timeout=timeout,
                    headers={"User-Agent": "YM Downloader/1.0 (Linux; personal use)"},
                )
            return self._session

    @property
    def api(self):
        api = self.api_provider()
        if api is None:
            raise DownloadPermanentError("Аккаунт не авторизован. Войдите в Яндекс.Музыку.")
        return api

    # ------------------------------------------------------------------ quality
    async def choose_quality(self, track: TrackData, requested: str) -> QualityChoice:
        api = self.api
        requested = requested if requested in ("mp3_192", "mp3_320", "flac") else "mp3_320"
        want_flac = requested == "flac"
        # После неудачного FLAC всегда откатываемся на максимальный MP3,
        # даже если пользователь выбрал lossless.
        want_bitrate = 192 if requested == "mp3_192" else 320
        notes: list[str] = []

        if want_flac:
            if not api.has_plus:
                notes.append("FLAC недоступен без Плюса — скачано MP3 320")
            else:
                try:
                    file_info = await api.track_file_info(track.id)
                    download = getattr(file_info, "download_info", None) if file_info else None
                    codec = str(getattr(download, "codec", "") or "").lower() if download else ""
                    if (
                        download is not None
                        and getattr(download, "url", None)
                        and codec in ("", "flac")
                    ):
                        return QualityChoice(
                            kind="flac",
                            codec="flac",
                            bitrate=int(getattr(download, "bitrate", 0) or 0),
                            extension=".flac",
                            label="FLAC · lossless",
                            url=download.url,
                            encrypted=str(getattr(download, "transport", "raw")) == "encraw",
                            key=getattr(download, "key", None),
                            note="",
                        )
                    notes.append("FLAC для этого трека недоступен — скачано MP3")
                except NoPlusError:
                    notes.append("FLAC недоступен без Плюса — скачано MP3 320")
                except AuthExpiredError:
                    raise
                except UserError as exc:
                    log.info("FLAC недоступен для %s: %s", track.id, exc)
                    notes.append("FLAC недоступен — скачано MP3 320")

        try:
            infos = await api.track_download_infos(track.id)
        except NoPlusError:
            raise DownloadPermanentError("Для скачивания этого трека нужен Яндекс Плюс.")
        except AuthExpiredError:
            raise
        except UnavailableError:
            raise
        except UserError as exc:
            raise DownloadPermanentError(exc.message) from exc

        mp3_infos = [i for i in infos if (i.codec or "").lower() == "mp3"]
        if not mp3_infos:
            mp3_infos = [i for i in infos if (i.codec or "").lower() in ("aac", "mp3")]
        if not mp3_infos:
            raise DownloadPermanentError("У трека нет доступного MP3-файла.")

        full = [i for i in mp3_infos if not getattr(i, "preview", False)]
        previews = [i for i in mp3_infos if getattr(i, "preview", False)]
        pool = full or previews
        exact = [i for i in pool if int(getattr(i, "bitrate_in_kbps", 0) or 0) == want_bitrate]
        chosen = exact[0] if exact else max(pool, key=lambda i: int(getattr(i, "bitrate_in_kbps", 0) or 0))
        actual_bitrate = int(getattr(chosen, "bitrate_in_kbps", 0) or 0)
        is_preview = bool(getattr(chosen, "preview", False))
        if actual_bitrate != want_bitrate:
            notes.append(f"{want_bitrate} кбит/с недоступен — скачано {actual_bitrate}")
        if is_preview:
            notes.append("Превью 30 секунд — нужен Яндекс Плюс")

        try:
            url = await chosen.get_direct_link_async()
        except AuthExpiredError:
            raise
        except UserError as exc:
            raise DownloadTransientError(f"Не удалось получить ссылку на файл: {exc.message}") from exc
        except Exception as exc:
            raise translate_api_error(exc) from exc

        codec = (chosen.codec or "mp3").lower()
        return QualityChoice(
            kind="mp3",
            codec=codec,
            bitrate=actual_bitrate,
            extension=".mp3",
            label=f"{codec.upper()} · {actual_bitrate} кбит/с" + (" (превью)" if is_preview else ""),
            url=url,
            preview=is_preview,
            note="; ".join(notes),
        )

    # ------------------------------------------------------------------ download
    async def download(
        self,
        track: TrackData,
        requested_quality: str,
        control: Control,
        progress: Callable[[int, int, float], None],
    ) -> DownloadResult:
        control.check()
        if not track.available:
            return DownloadResult(
                status="unavailable",
                note=track.unavailable_reason or "Трек недоступен в вашем регионе.",
            )
        quality = await self.choose_quality(track, requested_quality)
        control.check()

        ext = quality.extension
        dest = render_path(self.config.path_template, track, ext, self.config.download_dir)
        parent = dest.parent
        try:
            parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise translate_api_error(exc) from exc

        stale_path: Path | None = None

        if dest.exists() and self.config.skip_existing:
            if _mislabeled(dest):
                log.info("Перекачиваю файл с неверным расширением: %s", dest)
                stale_path = dest
            else:
                log.info("Пропуск: файл уже существует %s", dest)
                return DownloadResult(
                    status="skipped",
                    path=dest,
                    quality=quality.label,
                    size=dest.stat().st_size,
                    note="Файл уже существует",
                    preview=quality.preview,
                )
        history = self.cache.history_get(track.id)
        if history is not None and history.exists and self.config.skip_existing:
            history_path = Path(history.path)
            if _mislabeled(history_path):
                log.info("Перекачиваю по истории файл с неверным расширением: %s", history_path)
                stale_path = stale_path or history_path
            else:
                log.info("Пропуск по истории: %s", history_path)
                return DownloadResult(
                    status="skipped",
                    path=history_path,
                    quality=history.quality,
                    size=history.size,
                    note="Уже скачано ранее",
                    preview="превью" in (history.quality or "").lower(),
                )

        part = dest.with_name(f"{dest.stem}.part{dest.suffix}")
        need_estimate = self._estimate_bytes(track, quality)
        self._ensure_space(parent, need_estimate)

        downloaded = 0
        total = 0
        try:
            downloaded, total, speed = await self._download_stream(
                quality, part, control, progress, track
            )
        except PausedByUser:
            log.info("Загрузка %s поставлена на паузу", track.id)
            raise
        except CancelledByUser:
            self._remove(part)
            raise
        except (DownloadPermanentError, UnavailableError):
            self._remove(part)
            raise

        if total and downloaded < total:
            raise DownloadTransientError(
                f"Файл скачан не полностью ({downloaded} из {total} байт). Повторяем."
            )

        # Формат по факту: Яндекс может отдать MP3 на запрос lossless.
        actual_format = sniff_audio_file(part)
        if actual_format is not None and _apply_actual_format(quality, actual_format):
            old_dest = dest
            dest = render_path(
                self.config.path_template, track, quality.extension, self.config.download_dir
            )
            parent = dest.parent
            try:
                parent.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise translate_api_error(exc) from exc
            # Путь пересчитан — проверка пропуска должна повториться для нового
            # пути: иначе существующий X.mp3 молча перезаписывался «FLAC»-задачей,
            # для которой Яндекс в итоге отдал MP3.
            if dest != old_dest and dest.exists() and self.config.skip_existing and not _mislabeled(dest):
                self._remove(part)
                log.info("Пропуск: файл уже существует %s (после уточнения формата)", dest)
                return DownloadResult(
                    status="skipped",
                    path=dest,
                    quality=quality.label,
                    size=dest.stat().st_size,
                    note="Файл уже существует",
                    preview=quality.preview,
                )

        # Метаданные: обложка, текст, теги. Ошибки не ломают скачанный файл.
        lyrics_text = ""
        cover_bytes: bytes | None = None
        api = self.api
        want_cover = self.config.embed_tags or self.config.save_cover
        if want_cover:
            try:
                cover_bytes = await api.cover_bytes(track.cover_uri, "600x600") if track.cover_uri else None
            except Exception as exc:
                log.info("Обложка не получена для %s: %s", track.id, exc)
        if self.config.save_lyrics and (track.lyrics_available or track.description):
            try:
                if track.lyrics_available:
                    lyrics_text = await api.track_lyrics(track.id, lrc=True)
                if not lyrics_text and track.kind in ("episode", "chapter") and not track.description:
                    supplement = await api.track_supplement(track.id)
                    track.description = supplement.get("description", "") or track.description
            except Exception as exc:
                log.info("Текст не получен для %s: %s", track.id, exc)

        try:
            await asyncio.to_thread(
                self._finish_files,
                cover_bytes,
                parent,
                stale_path,
                part,
                dest,
                track,
                lyrics_text,
            )
        except OSError as exc:
            # Имя могло не подойти, либо диск переполнился в самом конце.
            if getattr(exc, "errno", None) == errno.ENOSPC:
                raise NoSpaceError() from exc
            raise DownloadPermanentError(f"Не удалось сохранить файл: {exc.strerror or exc}") from exc
        except Exception as exc:
            log.warning("Файл скачан, но финальная обработка не удалась: %s", exc)
            try:
                if part.exists():
                    await asyncio.to_thread(os.replace, part, dest)
            except OSError as move_exc:
                raise DownloadPermanentError(f"Не удалось переименовать файл: {move_exc}") from move_exc

        size = 0
        try:
            size = dest.stat().st_size
        except OSError:
            pass
        self.cache.history_add(track, dest, quality.label, size)
        note_parts = [quality.note] if quality.note else []
        if total and size and size != total:
            note_parts.append("Размер после обработки отличается от заявленного")
        return DownloadResult(
            status="done",
            path=dest,
            quality=quality.label,
            size=size,
            note="; ".join(note_parts),
            preview=quality.preview,
        )

    # ------------------------------------------------------------------ stream
    async def _download_stream(
        self,
        quality: QualityChoice,
        part: Path,
        control: Control,
        progress: Callable[[int, int, float], None],
        track: TrackData,
    ) -> tuple[int, int, float]:
        session = await self._get_session()
        offset = part.stat().st_size if part.exists() else 0
        headers: dict[str, str] = {}
        if offset:
            headers["Range"] = f"bytes={offset}-"
        try:
            async with session.get(quality.url, headers=headers, allow_redirects=True) as resp:
                if resp.status == 429:
                    retry_after = float(resp.headers.get("Retry-After", 5) or 5)
                    raise RateLimitedError(retry_after=retry_after)
                if resp.status == 403 or resp.status == 410:
                    raise DownloadTransientError("Ссылка на файл истекла. Повторяем загрузку с новой ссылкой.")
                if resp.status == 404:
                    raise UnavailableError("Файл не найден на сервере Яндекс.Музыки.")
                if resp.status == 416:
                    # .part больше или равен полному размеру — определим по Content-Range.
                    total = 0
                    match = _CONTENT_RANGE_UNSATISFIED_RE.search(
                        resp.headers.get("Content-Range", "")
                    )
                    if match:
                        total = int(match.group(1))
                    if offset and total and offset >= total:
                        if offset > total:
                            part.unlink(missing_ok=True)
                            raise DownloadTransientError("Локальный .part повреждён, начинаем заново.")
                        return offset, total, 0.0
                    part.unlink(missing_ok=True)
                    raise DownloadTransientError("Сервер не принял докачку. Начинаем файл заново.")
                if resp.status not in (200, 206):
                    raise translate_api_error(
                        aiohttp.ClientResponseError(
                            resp.request_info,
                            resp.history,
                            status=resp.status,
                            message=resp.reason or "",
                            headers=resp.headers,
                        )
                    )
                if resp.status == 200 and offset:
                    # Сервер проигнорировал Range — перезаписываем .part с нуля.
                    log.info("Сервер не поддерживает Range для %s, перезаписываю .part", track.id)
                    offset = 0

                total = 0
                range_match = _CONTENT_RANGE_RE.search(resp.headers.get("Content-Range", ""))
                if resp.status == 206 and offset and range_match:
                    served_start = int(range_match.group(1))
                    if served_start != offset:
                        # Сервер начал отдавать другой диапазон: дописывать нельзя.
                        part.unlink(missing_ok=True)
                        raise DownloadTransientError(
                            "Сервер вернул неверный диапазон докачки. Начинаем файл заново."
                        )
                if range_match:
                    try:
                        total = int(range_match.group(3))
                    except (TypeError, ValueError):
                        total = 0
                elif resp.content_length:
                    total = offset + int(resp.content_length)
                if total:
                    self._ensure_space(part.parent, max(0, total - offset) + 20 * 1024 * 1024)

                decryptor = None
                if quality.encrypted and quality.key:
                    decryptor = _make_decryptor(quality.key, offset)
                elif quality.encrypted and not quality.key:
                    raise DownloadPermanentError("Сервер не передал ключ расшифровки FLAC.")

                mode = "ab" if offset else "wb"
                import aiofiles

                async with aiofiles.open(part, mode) as fh:
                    downloaded = offset
                    start = time.monotonic()
                    last_time = start
                    last_bytes = downloaded
                    speed = 0.0
                    last_emit = 0.0
                    if total:
                        progress(downloaded, total, 0.0)
                    async for chunk in resp.content.iter_chunked(_CHUNK):
                        control.check()
                        if not chunk:
                            continue
                        if decryptor is not None:
                            chunk = decryptor.update(chunk)
                        await fh.write(chunk)
                        downloaded += len(chunk)
                        now = time.monotonic()
                        if now - last_emit >= 0.35:
                            elapsed = max(0.001, now - last_time)
                            instant = (downloaded - last_bytes) / elapsed
                            speed = instant if speed <= 0 else 0.7 * speed + 0.3 * instant
                            last_time = now
                            last_bytes = downloaded
                            progress(downloaded, total or 0, speed)
                            last_emit = now
                    await fh.flush()
                    elapsed = max(0.001, time.monotonic() - start)
                    if elapsed > 0:
                        speed = max(speed, (downloaded - offset) / elapsed)
                    progress(downloaded, total or downloaded, speed)
                    return downloaded, total or downloaded, speed
        except asyncio.TimeoutError as exc:
            raise DownloadTransientError("Таймаут при загрузке файла. Повторяем.") from exc
        except aiohttp.ClientError as exc:
            raise DownloadTransientError("Обрыв соединения при загрузке. Повторяем.") from exc
        except OSError as exc:
            if getattr(exc, "errno", None) == errno.ENOSPC:
                raise NoSpaceError() from exc
            raise DownloadPermanentError(
                f"Не удалось записать файл: {exc.strerror or exc}"
            ) from exc
        except CancelledByUser:
            raise
        except PausedByUser:
            raise

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _remove(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    @staticmethod
    def _estimate_bytes(track: TrackData, quality: QualityChoice) -> int:
        duration = max(30, int(track.duration_ms or 0) // 1000)
        if quality.kind == "flac":
            return max(25 * 1024 * 1024, int(duration * 180 * 1024))
        bitrate = max(128, quality.bitrate or 320)
        return max(12 * 1024 * 1024, int(duration * (bitrate * 1000 / 8) * 1.15) + 5 * 1024 * 1024)

    @staticmethod
    def _ensure_space(directory: Path, need_bytes: int) -> None:
        try:
            free = shutil.disk_usage(directory).free
        except OSError:
            return
        if free < need_bytes + 20 * 1024 * 1024:
            raise NoSpaceError(no_space_message(free, need_bytes))


def _make_decryptor(key_hex: str, offset: int):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

    key = bytes.fromhex(key_hex)
    counter = offset // 16
    skip = offset % 16
    cipher = Cipher(algorithms.AES(key), modes.CTR(counter.to_bytes(16, "big")))
    decryptor = cipher.decryptor()
    if skip:
        decryptor.update(b"\x00" * skip)
    return decryptor
