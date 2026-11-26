"""Источники контента: единый интерфейс Source → SourceResult (треки/карточки).

Все сетевые операции кэшируются в SQLite; при сетевой ошибке можно отдать
устаревший кэш, чтобы интерфейс оставался рабочим.
"""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Iterable, Sequence
from typing import Any

from .errors import AuthExpiredError, UnavailableError, UserError
from .models import (
    BrowseItem,
    PageAction,
    Section,
    SourceResult,
    TrackData,
    album_cover_uri,
    album_item,
    artist_cover_uri,
    artist_item,
    from_ym_track,
    playlist_cover_uri,
    playlist_item,
    user_item,
    tracks_word,
)

log = logging.getLogger(__name__)


CACHE_SCHEMA_VERSION = 2


class Source(ABC):
    """Базовый класс источника."""

    cache_key: str | None = None
    cache_kind: str = "source"

    def __init__(self, ctx: Any):
        self.ctx = ctx

    @property
    def api(self):
        return self.ctx.api

    @property
    def cache(self):
        return self.ctx.cache

    @property
    def config(self):
        return self.ctx.config

    @property
    def ttl(self) -> int:
        return int(self.config.cache_ttl_seconds)

    @property
    def storage_key(self) -> str | None:
        """Ключ в meta_cache с версией схемы.

        Версия меняется, когда меняется извлечение данных (например, обложек),
        чтобы старые записи без обложек не показывались после обновления.
        """
        if not self.cache_key:
            return None
        return f"v{CACHE_SCHEMA_VERSION}:{self.cache_key}"

    @abstractmethod
    async def fetch(self) -> SourceResult:
        ...

    def decorate(self, result: SourceResult) -> None:
        """Добавляет действия/подписи, которые не сериализуются в кэш."""

    async def load(self) -> SourceResult:
        key = self.storage_key
        cached_payload = None
        if key and self.ttl > 0:
            cached_payload = self.cache.meta_get(key, self.ttl)
        if cached_payload:
            try:
                result = SourceResult.from_cache_dict(cached_payload)
                self.decorate(result)
                return result
            except (KeyError, TypeError, ValueError) as exc:
                log.warning("Плохой кэш %s: %s", key, exc)
                cached_payload = None
        try:
            result = await self.fetch()
        except AuthExpiredError:
            raise
        except UserError as exc:
            stale = None
            if key:
                stale = self.cache.meta_get_stale(key)
            if stale:
                log.warning("Отдаю устаревший кэш %s после ошибки: %s", key, exc)
                result = SourceResult.from_cache_dict(stale)
                result.description = (result.description + "\n\n" if result.description else "") + (
                    "Показаны сохранённые данные: " + exc.message
                )
                self.decorate(result)
                return result
            raise
        if key and self.ttl > 0:
            try:
                self.cache.meta_put(key, self.cache_kind, result.to_cache_dict())
            except Exception as exc:
                log.warning("Не удалось закэшировать %s: %s", key, exc)
        self.decorate(result)
        return result

    def _notify(self, text: str) -> None:
        notifier = getattr(self.ctx, "notify", None)
        if callable(notifier):
            try:
                notifier(text)
            except Exception:
                pass


# --------------------------------------------------------------------------- helpers
async def gather_limited(limit: int, coros: Iterable[Any]) -> list[Any]:
    semaphore = asyncio.Semaphore(max(1, limit))

    async def _wrapped(coro):
        async with semaphore:
            return await coro

    return list(await asyncio.gather(*(_wrapped(c) for c in coros), return_exceptions=True))


def _tracks_section(key: str, title: str, tracks: Sequence[TrackData], note: str = "") -> Section:
    return Section(key=key, title=title, kind="tracks", tracks=list(tracks), note=note)


def _items_section(key: str, title: str, items: Sequence[BrowseItem], note: str = "") -> Section:
    return Section(key=key, title=title, kind="items", items=list(items), note=note)


def _album_tracks(album: Any, *, count_override: int | None = None) -> list[TrackData]:
    if album is None:
        return []
    album_kind = "track"
    meta = (getattr(album, "meta_type", "") or "").lower()
    album_type = (getattr(album, "type", "") or "").lower()
    title = (getattr(album, "title", "") or "").lower()
    if "podcast" in meta or album_type == "podcast":
        album_kind = "episode"
    elif "audiobook" in meta or "book" in meta or "аудиокниг" in title:
        album_kind = "chapter"
    volumes = list(getattr(album, "volumes", None) or [])
    total = count_override or getattr(album, "track_count", 0) or sum(len(v) for v in volumes) or 0
    tracks: list[TrackData] = []
    for disc_index, volume in enumerate(volumes, start=1):
        for index, track in enumerate(volume or (), start=1):
            tracks.append(
                from_ym_track(
                    track,
                    album=album,
                    number=index,
                    disc=disc_index,
                    kind=album_kind if album_kind != "track" else None,
                    album_track_count=total,
                )
            )
    return tracks


def _tracks_from_raw(raw_tracks: Sequence[Any], *, kind: str | None = None) -> list[TrackData]:
    out: list[TrackData] = []
    seen: set[str] = set()
    for track in raw_tracks:
        if track is None:
            continue
        data = from_ym_track(track, kind=kind)
        if data.id in seen:
            continue
        seen.add(data.id)
        out.append(data)
    return out


def _total_note(total: int | None, shown: int) -> str:
    if total and total > shown:
        return f"Показано {shown} из {total}"
    return ""


# --------------------------------------------------------------------------- likes
class LikesSource(Source):
    cache_key = "likes:all"
    cache_kind = "likes"

    async def fetch(self) -> SourceResult:
        results = await asyncio.gather(
            self.api.likes_tracks(),
            self.api.likes_albums(),
            self.api.likes_artists(),
            return_exceptions=True,
        )
        tracks_res, albums_res, artists_res = results
        errors = [r for r in results if isinstance(r, BaseException)]
        if len(errors) == 3:
            first = errors[0]
            if isinstance(first, AuthExpiredError):
                raise first
            raise first if isinstance(first, UserError) else UnavailableError(str(first))

        tracks = _tracks_from_raw(tracks_res) if not isinstance(tracks_res, BaseException) else []
        albums = [album_item(a) for a in albums_res] if not isinstance(albums_res, BaseException) else []
        artists = [artist_item(a) for a in artists_res] if not isinstance(artists_res, BaseException) else []

        sections = [
            _tracks_section("tracks", "Треки", tracks),
            _items_section("albums", "Альбомы", albums),
            _items_section("artists", "Артисты", artists),
        ]
        if errors:
            sections[0].note = "Часть данных не загрузилась: " + "; ".join(
                getattr(e, "message", str(e)) for e in errors
            )
        cover_uri = await self._likes_cover(tracks, albums)
        return SourceResult(
            title="Мне нравится",
            subtitle=(
                f"{len(tracks)} {tracks_word(len(tracks))} · "
                f"{len(albums)} альбомов · {len(artists)} артистов"
            ),
            cover_uri=cover_uri,
            sections=sections,
        )

    async def _likes_cover(
        self, tracks: Sequence[TrackData], albums: Sequence[BrowseItem]
    ) -> str | None:
        """Обложка раздела «Мне нравится».

        У спец-плейлиста (kind=3) есть штатная мозаичная обложка. Если её
        получить не удалось — берём обложку первого лайкнутого альбома/трека.
        """
        uid = getattr(self.api, "uid", None)
        if uid:
            try:
                playlist = await self.api.playlist(uid, 3)
                uri = playlist_cover_uri(playlist)
                if uri:
                    return uri
            except Exception as exc:
                log.debug("Не удалось получить обложку «Мне нравится»: %s", exc)
        for item in albums:
            if item.cover_uri:
                return item.cover_uri
        for track in tracks:
            if track.cover_uri:
                return track.cover_uri
        return None


# --------------------------------------------------------------------------- playlists
class OwnPlaylistsSource(Source):
    cache_key = "playlists:own"
    cache_kind = "playlists"

    async def fetch(self) -> SourceResult:
        playlists = await self.api.own_playlists()
        items = [playlist_item(p) for p in playlists]
        return SourceResult(
            title="Мои плейлисты",
            subtitle=f"{len(items)} плейлистов",
            sections=[_items_section("playlists", "Плейлисты", items)],
        )


class UserPlaylistsSource(Source):
    cache_kind = "playlists"

    def __init__(self, ctx: Any, uid: int | str, display_name: str = ""):
        super().__init__(ctx)
        self.uid = str(uid)
        self.display_name = display_name
        self.cache_key = f"users:{self.uid}:playlists"

    async def fetch(self) -> SourceResult:
        playlists = await self.api.user_playlists(self.uid)
        public = [p for p in playlists if getattr(p, "visibility", "public") != "private"]
        items = [playlist_item(p) for p in public]
        return SourceResult(
            title=self.display_name or "Плейлисты пользователя",
            subtitle=f"{len(items)} публичных плейлистов",
            sections=[_items_section("playlists", "Публичные плейлисты", items)],
        )


class PlaylistSource(Source):
    cache_kind = "playlist"

    def __init__(self, ctx: Any, uid: int | str, kind: int | str, title_hint: str = ""):
        super().__init__(ctx)
        self.uid = uid
        self.kind = kind
        self.title_hint = title_hint
        self.cache_key = f"playlist:{uid}:{kind}"

    async def fetch(self) -> SourceResult:
        playlist = await self.api.playlist(self.uid, self.kind)
        if playlist is None:
            raise UnavailableError("Плейлист не найден или недоступен.")
        raw = await self.api.playlist_tracks(playlist)
        tracks = _tracks_from_raw(raw)
        owner = getattr(playlist, "owner", None)
        owner_name = ""
        if owner is not None:
            owner_name = owner.display_name or owner.full_name or owner.login or ""
        count = getattr(playlist, "track_count", 0) or len(tracks)
        description = getattr(playlist, "description", "") or ""
        subtitle_parts = [x for x in (owner_name, f"{count} {tracks_word(count)}") if x]
        return SourceResult(
            title=playlist.title or self.title_hint or "Плейлист",
            subtitle=" · ".join(subtitle_parts),
            cover_uri=playlist_cover_uri(playlist),
            description=description,
            sections=[_tracks_section("tracks", "Треки", tracks)],
        )


# --------------------------------------------------------------------------- album
class AlbumSource(Source):
    cache_kind = "album"

    def __init__(self, ctx: Any, album_id: str | int, title_hint: str = ""):
        super().__init__(ctx)
        self.album_id = str(album_id)
        self.title_hint = title_hint
        self.cache_key = f"album:{self.album_id}"

    async def fetch(self) -> SourceResult:
        album = await self.api.album_with_tracks(self.album_id)
        if album is None:
            raise UnavailableError("Альбом, подкаст или аудиокнига не найдены.")
        tracks = _album_tracks(album)
        artists = ", ".join(a.name for a in (album.artists or []) if a.name)
        meta = (album.meta_type or "").lower()
        kind_title = "Альбом"
        if "podcast" in meta:
            kind_title = "Подкаст"
        elif "book" in meta or "аудиокниг" in (album.title or "").lower():
            kind_title = "Аудиокнига"
        parts = [kind_title]
        if album.year:
            parts.append(str(album.year))
        if tracks:
            parts.append(f"{len(tracks)} " + ("глава" if kind_title == "Аудиокнига" else "эпизод" if kind_title == "Подкаст" else "трек"))
        section_title = "Главы" if kind_title == "Аудиокнига" else "Эпизоды" if kind_title == "Подкаст" else "Треки"
        description = album.description or album.short_description or ""
        note = ""
        if not tracks:
            note = "В этом альбоме нет доступных треков."
        return SourceResult(
            title=album.title or self.title_hint or "Альбом",
            subtitle=" · ".join(parts) + (f" · {artists}" if artists else ""),
            cover_uri=album_cover_uri(album),
            description=description,
            sections=[_tracks_section("tracks", section_title, tracks, note=note)],
        )


# --------------------------------------------------------------------------- artist
class ArtistSource(Source):
    cache_kind = "artist"

    def __init__(self, ctx: Any, artist_id: str | int, title_hint: str = ""):
        super().__init__(ctx)
        self.artist_id = str(artist_id)
        self.title_hint = title_hint
        self.cache_key = f"artist:{self.artist_id}"
        self._albums: list[Any] = []

    async def fetch(self) -> SourceResult:
        info_result, albums_result = await asyncio.gather(
            self.api.artist_info(self.artist_id),
            self.api.artist_albums(self.artist_id),
            return_exceptions=True,
        )
        artist = None
        description = ""
        if not isinstance(info_result, BaseException) and info_result is not None:
            artist = info_result.artist
            description = info_result.description or ""
        albums = albums_result if isinstance(albums_result, list) else []
        if isinstance(albums_result, BaseException):
            log.info("Дискография артиста %s не загрузилась: %s", self.artist_id, albums_result)
        if artist is None and albums:
            artist = (albums[0].artists or [None])[0]
        if artist is None and isinstance(info_result, BaseException):
            raise info_result if isinstance(info_result, UserError) else UnavailableError("Артист не найден.")
        name = getattr(artist, "name", "") or self.title_hint or "Артист"
        self._albums = albums
        albums = sorted(albums, key=lambda a: (a.year or 0), reverse=True)
        groups: dict[str, list[BrowseItem]] = {"albums": [], "singles": [], "compilations": []}
        for album in albums:
            item = album_item(album)
            atype = (album.type or "").lower()
            if atype == "single":
                groups["singles"].append(item)
            elif atype == "compilation":
                groups["compilations"].append(item)
            else:
                groups["albums"].append(item)
        sections: list[Section] = []
        if groups["albums"]:
            sections.append(_items_section("albums", "Альбомы", groups["albums"]))
        if groups["singles"]:
            sections.append(_items_section("singles", "Синглы", groups["singles"]))
        if groups["compilations"]:
            sections.append(_items_section("compilations", "Сборники", groups["compilations"]))
        genres = ", ".join((getattr(artist, "genres", None) or [])[:4])
        subtitle = f"Дискография · {len(albums)} релизов" + (f" · {genres}" if genres else "")
        return SourceResult(
            title=name,
            subtitle=subtitle,
            cover_uri=artist_cover_uri(artist),
            description=(description or "")[:2000],
            sections=sections,
        )

    def decorate(self, result: SourceResult) -> None:
        async def _choose_all() -> None:
            await self.queue_all()

        result.actions = [
            PageAction(
                label="Выбрать всё",
                key="choose_all",
                callback=_choose_all,
                primary=True,
                tooltip="Поставить в очередь все треки со всех альбомов, синглов и сборников",
            )
        ]

    async def queue_all(self) -> int:
        if not self._albums:
            # после загрузки из кэша список пуст — получаем заново
            try:
                self._albums = await self.api.artist_albums(self.artist_id)
            except Exception as exc:
                self._notify(f"Не удалось получить дискографию: {exc}")
                return 0
        self._notify(f"Загружаю дискографию: {len(self._albums)} релизов…")
        sem = asyncio.Semaphore(3)

        async def _load(album: Any):
            async with sem:
                try:
                    full = await self.api.album_with_tracks(album.id)
                    return _album_tracks(full)
                except Exception as exc:
                    log.info("Альбом %s недоступен: %s", getattr(album, "id", "?"), exc)
                    return []

        chunks = await asyncio.gather(*(_load(a) for a in self._albums))
        tracks = [t for chunk in chunks for t in chunk]
        added = self.ctx.queue.add_tracks(tracks)
        self._notify(f"В очередь добавлено {added} {tracks_word(added)} из дискографии")
        return added


# --------------------------------------------------------------------------- search
class SearchSource(Source):
    cache_kind = "search"

    def __init__(self, ctx: Any, query: str):
        super().__init__(ctx)
        self.query = query.strip()
        self.cache_key = f"search:{self.query.casefold()}"

    async def fetch(self) -> SourceResult:
        if not self.query:
            raise UserError("Введите поисковый запрос.")
        all_res, podcast_res, episode_res = await asyncio.gather(
            self.api.search(self.query, "all"),
            self.api.search(self.query, "podcast"),
            self.api.search(self.query, "podcast_episode"),
            return_exceptions=True,
        )
        if isinstance(all_res, BaseException) and isinstance(podcast_res, BaseException):
            first = all_res if not isinstance(all_res, AuthExpiredError) else podcast_res
            if isinstance(first, AuthExpiredError):
                raise first
            raise first if isinstance(first, UserError) else UserError(str(first))

        tracks: list[TrackData] = []
        albums: list[BrowseItem] = []
        artists: list[BrowseItem] = []
        playlists: list[BrowseItem] = []
        users: list[BrowseItem] = []
        podcasts: list[BrowseItem] = []
        notes: list[str] = []
        total_tracks = 0

        if not isinstance(all_res, BaseException) and all_res is not None:
            if all_res.tracks:
                tracks.extend(_tracks_from_raw(all_res.tracks.results))
                total_tracks += all_res.tracks.total
            if all_res.albums:
                albums.extend(album_item(a) for a in all_res.albums.results)
            if all_res.artists:
                artists.extend(artist_item(a) for a in all_res.artists.results)
            if all_res.playlists:
                playlists.extend(playlist_item(p) for p in all_res.playlists.results)
            if all_res.users:
                users.extend(user_item(u) for u in all_res.users.results)
            if getattr(all_res, "misspell_result", None):
                notes.append(f"Возможно, вы имели в виду: {all_res.misspell_result}")
        if not isinstance(episode_res, BaseException) and episode_res is not None:
            episodes = getattr(episode_res, "podcast_episodes", None)
            if episodes:
                tracks.extend(_tracks_from_raw(episodes.results, kind="episode"))
                total_tracks += episodes.total
        if not isinstance(podcast_res, BaseException) and podcast_res is not None:
            podcasts_result = getattr(podcast_res, "podcasts", None)
            if podcasts_result:
                podcasts.extend(album_item(a) for a in podcasts_result.results)

        note_text = " · ".join(notes)
        sections = [
            _tracks_section("tracks", "Треки", tracks, note=note_text or _total_note(total_tracks, len(tracks))),
            _items_section("albums", "Альбомы", albums, note=_total_note(all_res.albums.total if not isinstance(all_res, BaseException) and all_res and all_res.albums else 0, len(albums))),
            _items_section("artists", "Артисты", artists, note=_total_note(all_res.artists.total if not isinstance(all_res, BaseException) and all_res and all_res.artists else 0, len(artists))),
            _items_section("playlists", "Плейлисты", playlists, note=_total_note(all_res.playlists.total if not isinstance(all_res, BaseException) and all_res and all_res.playlists else 0, len(playlists))),
            _items_section("podcasts", "Подкасты", podcasts),
            _items_section("users", "Пользователи", users, note="Откройте пользователя, чтобы увидеть его публичные плейлисты"),
        ]
        sections = [s for s in sections if s.kind == "tracks" and s.tracks or s.items or s.note]
        return SourceResult(
            title=f"Поиск: {self.query}",
            subtitle="Найдено в Яндекс.Музыке",
            sections=sections,
        )


# --------------------------------------------------------------------------- discovery
class ChartSource(Source):
    cache_key = "chart"
    cache_kind = "chart"

    async def fetch(self) -> SourceResult:
        chart_info = await self.api.chart()
        playlist = getattr(chart_info, "chart", None) if chart_info else None
        if playlist is None:
            raise UnavailableError("Чарт сейчас недоступен.")
        raw = await self.api.playlist_tracks(playlist)
        tracks = _tracks_from_raw(raw)
        description = getattr(chart_info, "chart_description", "") or ""
        return SourceResult(
            title=getattr(chart_info, "title", None) or "Чарт Яндекс.Музыки",
            subtitle=f"Обновляется ежедневно · {len(tracks)} {tracks_word(len(tracks))}",
            cover_uri=playlist_cover_uri(playlist),
            description=description,
            sections=[_tracks_section("tracks", "Чарт", tracks)],
        )


class NewReleasesSource(Source):
    cache_key = "new:all"
    cache_kind = "new"

    async def fetch(self) -> SourceResult:
        releases, new_playlists = await asyncio.gather(
            self.api.new_releases(),
            self.api.new_playlists(),
            return_exceptions=True,
        )
        if isinstance(releases, BaseException) and isinstance(new_playlists, BaseException):
            raise releases if isinstance(releases, UserError) else UnavailableError("Новинки недоступны.")
        album_items: list[BrowseItem] = []
        playlist_items: list[BrowseItem] = []
        if not isinstance(releases, BaseException) and releases is not None:
            ids = list(getattr(releases, "new_releases", None) or [])
            albums = await self.api.albums(ids[:120])
            album_items = [album_item(a) for a in albums]
        if not isinstance(new_playlists, BaseException) and new_playlists is not None:
            ids = list(getattr(new_playlists, "new_playlists", None) or [])
            playlist_ids = [f"{p.uid}:{p.kind}" for p in ids[:60]]
            playlists = await self.api.playlists_by_ids(playlist_ids)
            playlist_items = [playlist_item(p) for p in playlists]
        sections = [
            _items_section("albums", "Новые альбомы", album_items),
            _items_section("playlists", "Новые плейлисты", playlist_items),
        ]
        return SourceResult(
            title="Новинки",
            subtitle=f"{len(album_items)} новых альбомов · {len(playlist_items)} плейлистов",
            sections=sections,
        )


class FeedSource(Source):
    cache_key = "feed"
    cache_kind = "feed"

    _GENERATED_TITLES = {
        "playlistOfTheDay": "Плейлист дня",
        "neverHeard": "Дежавю",
        "recentTracks": "Премьера",
        "missedLikes": "Тайник",
        "podcasts": "Подкасты недели",
        "origin": "Волна",
    }

    async def fetch(self) -> SourceResult:
        feed = await self.api.feed()
        if feed is None:
            raise UnavailableError("Фид пока пуст. Послушайте музыку или пройдите визард в Яндекс.Музыке.")
        generated_items: list[BrowseItem] = []
        for generated in getattr(feed, "generated_playlists", None) or []:
            playlist = getattr(generated, "data", None)
            if playlist is None:
                continue
            item = playlist_item(playlist)
            item.title = self._GENERATED_TITLES.get(getattr(generated, "type", ""), item.title)
            item.subtitle = getattr(generated, "preview_description", None) or item.subtitle
            generated_items.append(item)

        event_tracks: list[TrackData] = []
        event_albums: list[BrowseItem] = []
        event_artists: list[BrowseItem] = []
        seen_album: set[str] = set()
        seen_artist: set[str] = set()
        seen_track: set[str] = set()
        for day in getattr(feed, "days", None) or []:
            for track in getattr(day, "tracks_to_play", None) or []:
                data = from_ym_track(track)
                if data.id not in seen_track:
                    seen_track.add(data.id)
                    event_tracks.append(data)
            for event in getattr(day, "events", None) or []:
                for track in getattr(event, "tracks", None) or []:
                    data = from_ym_track(track)
                    if data.id not in seen_track:
                        seen_track.add(data.id)
                        event_tracks.append(data)
                for album_event in getattr(event, "albums", None) or []:
                    album = getattr(album_event, "album", None)
                    if album is not None and str(album.id) not in seen_album:
                        seen_album.add(str(album.id))
                        event_albums.append(album_item(album))
                for artist_event in getattr(event, "artists", None) or []:
                    artist = getattr(artist_event, "artist", None)
                    if artist is not None and str(artist.id) not in seen_artist:
                        seen_artist.add(str(artist.id))
                        event_artists.append(artist_item(artist))
        sections = [
            _items_section("generated", "Подобрано для вас", generated_items),
            _tracks_section("tracks", "Треки для вас", event_tracks),
            _items_section("albums", "Альбомы для вас", event_albums),
            _items_section("artists", "Артисты для вас", event_artists),
        ]
        sections = [s for s in sections if s.tracks or s.items]
        return SourceResult(
            title="Моя волна",
            subtitle=f"Фид на {getattr(feed, 'today', 'сегодня')}",
            sections=sections,
        )


class PodcastsSource(Source):
    cache_key = "podcasts"
    cache_kind = "podcasts"

    async def fetch(self) -> SourceResult:
        landing = await self.api.podcasts()
        if landing is None:
            raise UnavailableError("Подкасты недоступны.")
        ids = list(getattr(landing, "podcasts", None) or [])
        albums = await self.api.albums(ids[:120])
        items = [album_item(a) for a in albums]
        return SourceResult(
            title="Подкасты и книги",
            subtitle="Подкасты Яндекс.Музыки",
            description=(
                "Аудиокниги и главы открываются так же, как альбомы: найдите книгу через поиск "
                "и откройте её — все главы будут доступны в таблице."
            ),
            sections=[_items_section("podcasts", "Подкасты", items)],
        )


class InlineTracksSource(Source):
    """Источник с уже готовыми треками (например, события фида)."""

    def __init__(self, ctx: Any, title: str, tracks: Sequence[TrackData], subtitle: str = ""):
        super().__init__(ctx)
        self.title = title
        self.tracks = list(tracks)
        self.subtitle = subtitle

    async def fetch(self) -> SourceResult:
        return SourceResult(
            title=self.title,
            subtitle=self.subtitle,
            sections=[_tracks_section("tracks", "Треки", self.tracks)],
        )


__all__ = [
    "Source",
    "LikesSource",
    "OwnPlaylistsSource",
    "UserPlaylistsSource",
    "PlaylistSource",
    "AlbumSource",
    "ArtistSource",
    "SearchSource",
    "ChartSource",
    "NewReleasesSource",
    "FeedSource",
    "PodcastsSource",
    "InlineTracksSource",
]
