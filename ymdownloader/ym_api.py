"""Асинхронная обёртка над yandex-music API.

Здесь собраны все сетевые операции, повторы при временных ошибках,
кэширование деталей качества и единая обработка ошибок.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from yandex_music import ClientAsync, FileInfo, Track
from yandex_music.exceptions import (
    NetworkError as YmNetworkError,
    TimedOutError,
    UnauthorizedError,
    YandexMusicError,
)

from .cache import Cache
from .config import Config
from .errors import (
    AccessDeniedError,
    AuthExpiredError,
    NoNetworkError,
    translate_api_error,
)
from .models import AccountInfo, cover_url

log = logging.getLogger(__name__)


class YandexAPI:
    def __init__(
        self,
        token: str,
        config: Config,
        cache: Cache,
        *,
        account: AccountInfo | None = None,
        on_auth_lost: Callable[[], None] | None = None,
    ):
        self.token = token
        self.config = config
        self.cache = cache
        self.account = account or AccountInfo()
        self.on_auth_lost = on_auth_lost
        self.schema_warnings = 0
        self._auth_lost_fired = False
        self._connected = False
        self._connect_lock = asyncio.Lock()
        self._client = ClientAsync(token=token, on_schema_mismatch=self._schema_mismatch)

    # ------------------------------------------------------------------ lifecycle
    def _schema_mismatch(self, mismatch: Any) -> None:
        self.schema_warnings += 1
        try:
            description = mismatch.describe()
        except Exception:
            description = repr(mismatch)
        log.warning("Схема API разошлась с моделью:\n%s", description)

    def _auth_lost(self) -> None:
        if self._auth_lost_fired:
            return
        self._auth_lost_fired = True
        log.warning("Токен Яндекс.Музыки больше не действителен")
        if self.on_auth_lost is not None:
            try:
                self.on_auth_lost()
            except Exception as exc:  # UI не должен ломать сетевой слой
                log.exception("Ошибка в обработчике потери авторизации: %s", exc)

    @property
    def client(self) -> ClientAsync:
        return self._client

    @property
    def has_plus(self) -> bool:
        return self.account.has_plus

    @property
    def uid(self) -> int | None:
        return self.account.uid

    async def _unauthorized_error(self, exc: BaseException) -> Exception:
        """Отличает истёкший токен (401) от запрета на ресурс (403).

        Библиотека yandex-music отдаёт UnauthorizedError и для 401, и для 403.
        Проверяем токен отдельным запросом статуса аккаунта: если он жив,
        значит запрос запрещён из-за подписки/региона, а не из-за токена.
        """
        try:
            status = await asyncio.wait_for(self._client.account_status(), timeout=15)
        except UnauthorizedError:
            self._auth_lost()
            return AuthExpiredError()
        except (YmNetworkError, TimedOutError, asyncio.TimeoutError) as net_exc:
            log.warning("Не удалось проверить токен после ответа 401/403: %s", net_exc)
            return NoNetworkError()
        except Exception:
            log.exception("Ошибка проверки токена после ответа 401/403")
            return AccessDeniedError()
        if status is not None:
            self.account = AccountInfo.from_status(status)
            self._connected = True
        message = str(exc).casefold()
        if any(word in message for word in ("token", "токен", "expired", "истек")):
            self._auth_lost()
            return AuthExpiredError()
        return AccessDeniedError(
            "Яндекс.Музыка отклонила запрос: возможно, для трека нужен Плюс "
            "или он недоступен в вашем регионе."
        )

    async def _ensure_ready(self) -> None:
        if self._connected:
            return
        async with self._connect_lock:
            if self._connected:
                return
            try:
                await asyncio.wait_for(self._client.init(), timeout=30)
            except UnauthorizedError as exc:
                raise await self._unauthorized_error(exc) from exc
            except (YmNetworkError, TimedOutError, asyncio.TimeoutError) as exc:
                raise translate_api_error(exc) from exc
            self.account = AccountInfo.from_status(self._client.me)
            self._connected = True

    async def connect(self) -> AccountInfo:
        await self._ensure_ready()
        return self.account

    async def refresh_account(self) -> AccountInfo:
        await self._call(self._client.account_status)
        self.account = AccountInfo.from_status(self._client.me)
        self._connected = True
        return self.account

    async def close(self) -> None:
        # У клиента библиотеки нет долгоживущей aiohttp-сессии.
        self._connected = False

    # ------------------------------------------------------------------ retry wrapper
    async def _call(
        self,
        func: Callable[..., Awaitable[Any]],
        *args: Any,
        retries: int = 2,
        timeout: float | None = 30.0,
        **kwargs: Any,
    ) -> Any:
        last_exc: BaseException | None = None
        for attempt in range(retries + 1):
            try:
                if timeout is not None:
                    return await asyncio.wait_for(func(*args, **kwargs), timeout=timeout)
                return await func(*args, **kwargs)
            except UnauthorizedError as exc:
                raise await self._unauthorized_error(exc) from exc
            except (YmNetworkError, TimedOutError, asyncio.TimeoutError, YandexMusicError) as exc:
                error = translate_api_error(exc)
                last_exc = exc
                if attempt < retries and error.transient:
                    delay = getattr(error, "retry_after", 0) or (1.2 * (2**attempt))
                    log.info(
                        "Повтор запроса %s через %.1f с (%s/%s): %s",
                        getattr(func, "__name__", "api"),
                        delay,
                        attempt + 1,
                        retries,
                        error.message,
                    )
                    await asyncio.sleep(min(delay, 15.0))
                    continue
                raise error from exc
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.exception("Неожиданная ошибка API: %s", exc)
                raise translate_api_error(exc) from exc
        if last_exc is not None:
            raise translate_api_error(last_exc) from last_exc
        raise translate_api_error(RuntimeError("unknown API error"))

    # ------------------------------------------------------------------ tracks
    async def tracks_full(self, track_ids: Sequence[str | int]) -> list[Track]:
        """Загружает полные треки пачками, сохраняя порядок."""
        ids = [str(i) for i in dict.fromkeys(str(i) for i in track_ids)]
        if not ids:
            return []
        out: list[Track] = []
        for start in range(0, len(ids), 90):
            chunk = ids[start : start + 90]
            tracks = await self._call(self._client.tracks, chunk)
            if tracks:
                out.extend(tracks)
        if len(out) == len(ids):
            return out
        by_id: dict[str, Track] = {}
        for track in out:
            by_id[str(track.id)] = track
            for album in track.albums or ():
                by_id[f"{track.id}:{album.id}"] = track
        return [by_id[i] for i in ids if i in by_id]

    async def track(self, track_id: str | int) -> Track | None:
        tracks = await self._call(self._client.tracks, [str(track_id)])
        return tracks[0] if tracks else None

    async def track_download_infos(self, track_id: str | int) -> list[Any]:
        return await self._call(self._client.tracks_download_info, str(track_id)) or []

    async def track_file_info(self, track_id: str | int) -> FileInfo | None:
        return await self._call(
            self._client.tracks_file_info,
            str(track_id),
            "lossless",
            ["flac"],
            "encraw",
        )

    async def track_lyrics(self, track_id: str | int, lrc: bool = True) -> str:
        cache_key = f"lyrics:{track_id}:{'lrc' if lrc else 'text'}"
        cached = self.cache.meta_get(cache_key, self.config.cache_ttl_seconds)
        if cached and isinstance(cached.get("text"), str):
            return cached["text"]
        lyrics = None
        if lrc:
            try:
                lyrics = await self._call(self._client.tracks_lyrics, str(track_id), "LRC", retries=0)
            except Exception as exc:
                log.info("LRC-текст недоступен для %s: %s", track_id, exc)
                lyrics = None
        if lyrics is None:
            try:
                lyrics = await self._call(self._client.tracks_lyrics, str(track_id), "TEXT", retries=1)
            except Exception as exc:
                log.info("Текст недоступен для %s: %s", track_id, exc)
                return ""
        if lyrics is None:
            return ""
        try:
            text = await self._call(lyrics.fetch_lyrics_async, timeout=30)
        except Exception as exc:
            log.info("Не удалось скачать текст %s: %s", track_id, exc)
            return ""
        self.cache.meta_put(cache_key, "lyrics", {"text": text or ""})
        return text or ""

    async def track_similar(self, track_id: str | int) -> list[Any]:
        """Похожие треки в виде TrackData (для панели информации)."""
        from .models import TrackData, from_ym_track

        key = f"similar:{track_id}"
        cached = self.cache.meta_get(key, self.config.cache_ttl_seconds)
        if cached and isinstance(cached.get("tracks"), list):
            return [TrackData.from_dict(t) for t in cached["tracks"]]
        result = await self._call(self._client.tracks_similar, str(track_id))
        if result is None:
            return []
        tracks = list(result.similar_tracks or [])
        data = [from_ym_track(t) for t in tracks]
        self.cache.meta_put(
            key,
            "similar",
            {"tracks": [t.to_dict() for t in data]},
        )
        return data

    async def track_supplement(self, track_id: str | int) -> dict[str, Any]:
        key = f"supplement:{track_id}"
        cached = self.cache.meta_get(key, self.config.cache_ttl_seconds * 7)
        if cached:
            return cached
        supplement = await self._call(self._client.track_supplement, str(track_id))
        data: dict[str, Any] = {}
        if supplement is not None:
            data["description"] = supplement.description or ""
            if supplement.lyrics is not None:
                data["lyrics_preview"] = supplement.lyrics.lyrics or supplement.lyrics.full_lyrics or ""
        self.cache.meta_put(key, "supplement", data)
        return data

    async def quality_details(self, track_id: str | int) -> dict[str, Any]:
        """Все доступные битрейты (MP3) + признак FLAC. Кэшируется."""
        key = f"quality:{track_id}:{int(self.has_plus)}"
        cached = self.cache.meta_get(key, max(self.config.cache_ttl_seconds, 6 * 3600))
        if cached:
            return cached
        items: list[dict[str, Any]] = []
        seen: set[tuple[str, int, bool]] = set()
        try:
            infos = await self.track_download_infos(track_id)
        except Exception as exc:
            log.info("Не удалось получить битрейты %s: %s", track_id, exc)
            infos = []
        for info in infos:
            codec = (info.codec or "").lower()
            if codec not in ("mp3", "aac"):
                continue
            marker = (codec, int(info.bitrate_in_kbps), bool(info.preview))
            if marker in seen:
                continue
            seen.add(marker)
            label = f"{codec.upper()} · {info.bitrate_in_kbps}"
            if info.preview:
                label += " (превью)"
            items.append(
                {
                    "codec": codec,
                    "bitrate": int(info.bitrate_in_kbps),
                    "label": label,
                    "preview": bool(info.preview),
                    "available": True,
                }
            )
        has_lossless = False
        lossless_available = False
        if self.has_plus:
            try:
                file_info = await self.track_file_info(track_id)
                download = getattr(file_info, "download_info", None) if file_info else None
                if download is not None:
                    has_lossless = True
                    lossless_available = True
                    items.insert(
                        0,
                        {
                            "codec": "flac",
                            "bitrate": int(getattr(download, "bitrate", 0) or 0),
                            "label": "FLAC · lossless",
                            "preview": False,
                            "available": True,
                        },
                    )
            except Exception as exc:
                log.info("FLAC недоступен для %s: %s", track_id, exc)
        else:
            items.insert(
                0,
                {
                    "codec": "flac",
                    "bitrate": 0,
                    "label": "FLAC · нужен Плюс",
                    "preview": False,
                    "available": False,
                },
            )
        items.sort(key=lambda x: (not x["available"], x["codec"] != "flac", -x["bitrate"]))
        data = {"items": items, "has_lossless": has_lossless, "lossless_available": lossless_available}
        self.cache.meta_put(key, "quality", data)
        return data

    async def cover_bytes(self, uri: str, size: str = "600x600") -> bytes | None:
        url = cover_url(uri, size)
        if not url:
            return None
        try:
            return await self._call(self._client.request.retrieve, url, timeout=30)
        except Exception as exc:
            log.info("Не удалось скачать обложку %s: %s", url, exc)
            return None

    # ------------------------------------------------------------------ likes/playlists
    async def likes_tracks(self) -> list[Track]:
        await self._ensure_ready()
        tracks_list = await self._call(self._client.users_likes_tracks)
        if tracks_list is None or not tracks_list.tracks:
            return []
        ids = [t.track_id for t in tracks_list.tracks]
        return await self.tracks_full(ids)

    async def likes_albums(self) -> list[Any]:
        await self._ensure_ready()
        likes = await self._call(self._client.users_likes_albums) or []
        return [like.album for like in likes if getattr(like, "album", None) is not None]

    async def likes_artists(self) -> list[Any]:
        await self._ensure_ready()
        likes = await self._call(self._client.users_likes_artists) or []
        return [like.artist for like in likes if getattr(like, "artist", None) is not None]

    async def own_playlists(self) -> list[Any]:
        await self._ensure_ready()
        return await self._call(self._client.users_playlists_list) or []

    async def user_playlists(self, uid: int | str) -> list[Any]:
        await self._ensure_ready()
        return await self._call(self._client.users_playlists_list, uid) or []

    async def playlist(self, uid: int | str, kind: int | str) -> Any:
        await self._ensure_ready()
        playlist = await self._call(self._client.users_playlists, kind, uid)
        if isinstance(playlist, list):
            playlist = playlist[0] if playlist else None
        return playlist

    async def playlist_tracks(self, playlist: Any) -> list[Track]:
        if playlist is None:
            return []
        shorts = list(getattr(playlist, "tracks", None) or [])
        if not shorts:
            try:
                fetched = await self._call(playlist.fetch_tracks_async)
                shorts = list(fetched or [])
            except Exception as exc:
                log.info("Не удалось получить треки плейлиста: %s", exc)
                return []
        ids: list[str] = []
        for short in shorts:
            if getattr(short, "track", None) is not None:
                ids.append(str(short.track.id))
            else:
                ids.append(short.track_id)
        tracks = await self.tracks_full(ids)
        if len(tracks) == len(ids):
            return tracks
        by_id: dict[str, Track] = {}
        for track in tracks:
            by_id[str(track.id)] = track
            for album in track.albums or ():
                by_id[f"{track.id}:{album.id}"] = track
        result: list[Track] = []
        for short in shorts:
            track = None
            if getattr(short, "track", None) is not None:
                track = short.track
            if track is None:
                track = by_id.get(short.track_id) or by_id.get(str(short.id))
            if track is not None:
                result.append(track)
        return result

    # ------------------------------------------------------------------ albums/artists
    async def albums(self, album_ids: Sequence[str | int]) -> list[Any]:
        ids = list(dict.fromkeys(str(i) for i in album_ids))
        if not ids:
            return []
        out: list[Any] = []
        for start in range(0, len(ids), 50):
            chunk = ids[start : start + 50]
            albums = await self._call(self._client.albums, chunk)
            out.extend(albums or [])
        return out

    async def album_with_tracks(self, album_id: str | int) -> Any:
        await self._ensure_ready()
        return await self._call(self._client.albums_with_tracks, str(album_id))

    async def artists(self, artist_ids: Sequence[str | int]) -> list[Any]:
        out: list[Any] = []
        for artist_id in artist_ids:
            artists = await self._call(self._client.artists, [str(artist_id)])
            out.extend(artists or [])
        return out

    async def artist_info(self, artist_id: str | int) -> Any:
        await self._ensure_ready()
        return await self._call(self._client.artists_info, str(artist_id))

    async def artist_albums(self, artist_id: str | int, max_pages: int = 10) -> list[Any]:
        await self._ensure_ready()
        out: list[Any] = []
        page = 0
        seen: set[str] = set()
        while page < max_pages:
            result = await self._call(
                self._client.artists_direct_albums, str(artist_id), page, 100, "year"
            )
            albums = list(getattr(result, "albums", None) or [])
            new = 0
            for album in albums:
                album_id = str(album.id)
                if album_id in seen:
                    continue
                seen.add(album_id)
                out.append(album)
                new += 1
            pager = getattr(result, "pager", None) if result else None
            total = getattr(pager, "total", 0) if pager else 0
            if not albums or new == 0 or (total and len(out) >= total):
                break
            page += 1
        return out

    async def artist_similar(self, artist_id: str | int) -> list[Any]:
        result = await self._call(self._client.artists_similar, str(artist_id))
        return list(getattr(result, "artists", None) or []) if result else []

    # ------------------------------------------------------------------ discovery
    async def search(self, query: str, type_: str = "all", page: int = 0) -> Any:
        await self._ensure_ready()
        return await self._call(self._client.search, query, False, type_, page)

    async def suggestions(self, part: str) -> list[str]:
        await self._ensure_ready()
        result = await self._call(self._client.search_suggest, part, retries=0, timeout=10)
        if result is None:
            return []
        return list(getattr(result, "suggestions", None) or [])[:10]

    async def chart(self) -> Any:
        await self._ensure_ready()
        return await self._call(self._client.chart)

    async def new_releases(self) -> Any:
        await self._ensure_ready()
        return await self._call(self._client.new_releases)

    async def new_playlists(self) -> Any:
        await self._ensure_ready()
        return await self._call(self._client.new_playlists)

    async def feed(self) -> Any:
        await self._ensure_ready()
        return await self._call(self._client.feed)

    async def podcasts(self) -> Any:
        await self._ensure_ready()
        return await self._call(self._client.podcasts)

    async def playlists_by_ids(self, playlist_ids: Sequence[str]) -> list[Any]:
        ids = list(dict.fromkeys(playlist_ids))
        if not ids:
            return []
        out: list[Any] = []
        for start in range(0, len(ids), 30):
            chunk = ids[start : start + 30]
            result = await self._call(self._client.playlists, chunk)
            playlists = getattr(result, "playlists", None) if result else None
            out.extend(playlists or [])
        return out
