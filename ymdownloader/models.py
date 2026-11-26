"""Унифицированные модели данных для UI и кэша."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime
from typing import Any, Awaitable, Callable, Iterable

from yandex_music import Album, Artist, Playlist, Track, User

COVER_SIZES = ("200x200", "400x400", "600x600")


# --------------------------------------------------------------------------- utils
def format_duration(ms: int | None) -> str:
    if not ms or ms < 0:
        return "—"
    seconds = int(ms // 1000)
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_size(size: int | float | None) -> str:
    if size is None or size <= 0:
        return "—"
    value = float(size)
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if value < 1024 or unit == "ТБ":
            if unit == "Б":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} ТБ"


def format_speed(bytes_per_second: float | None) -> str:
    if not bytes_per_second or bytes_per_second <= 0:
        return "0 Б/с"
    return f"{format_size(bytes_per_second)}/с"


def plural_ru(count: int, one: str, few: str, many: str) -> str:
    """Русское склонение: 1 трек, 2 трека, 5 треков."""
    count = abs(int(count))
    if count % 10 == 1 and count % 100 != 11:
        return one
    if 2 <= count % 10 <= 4 and not 12 <= count % 100 <= 14:
        return few
    return many


def tracks_word(count: int) -> str:
    return plural_ru(count, "трек", "трека", "треков")


def cover_url(uri: str | None, size: str = "200x200") -> str | None:
    """Превращает cover_uri из API в URL нужного размера."""
    if not uri:
        return None
    if uri.startswith(("http://", "https://")):
        return uri.replace("%%", size)
    return "https://" + uri.replace("%%", size)


def _names(artists: Iterable[Artist] | None) -> list[str]:
    result: list[str] = []
    for artist in artists or ():
        name = getattr(artist, "name", None)
        if name and name not in result:
            result.append(name)
    return result


def _join_names(artists: Iterable[Artist] | None, fallback: str = "Неизвестный исполнитель") -> str:
    return ", ".join(_names(artists)) or fallback


def _year_from_date(value: str | None) -> int | None:
    if not value:
        return None
    try:
        return int(str(value)[:4])
    except (TypeError, ValueError):
        return None


def _cover_uri_from(value: Any) -> str | None:
    """Достаёт URI-шаблон обложки из Cover, dict или строки.

    У мозаичных обложек (плейлисты, подборки) нет ``uri`` — картинки лежат
    в ``items_uri``. Берём первый элемент, если он есть.
    """
    if not value:
        return None
    if isinstance(value, str):
        return value or None
    if isinstance(value, dict):
        uri = value.get("uri")
        if uri:
            return uri
        items = value.get("items_uri") or value.get("items")
        if isinstance(items, (list, tuple)):
            for item in items:
                uri = _cover_uri_from(item)
                if uri:
                    return uri
        return None
    uri = getattr(value, "uri", None)
    if uri:
        return uri
    items = getattr(value, "items_uri", None)
    if isinstance(items, (list, tuple)):
        for item in items:
            uri = _cover_uri_from(item)
            if uri:
                return uri
    # Некоторые версии клиента отдают обложку методом.
    try:
        data = value()
    except Exception:
        data = None
    if data is not None and data is not value:
        return _cover_uri_from(data)
    return None


def album_cover_uri(album: Album | None) -> str | None:
    if album is None:
        return None
    for attr in ("cover_uri", "cover", "cover_without_text"):
        uri = _cover_uri_from(getattr(album, attr, None))
        if uri:
            return uri
    return None


def artist_cover_uri(artist: Artist | None) -> str | None:
    if artist is None:
        return None
    for attr in ("cover_uri", "cover", "cover_without_text", "og_image", "image"):
        uri = _cover_uri_from(getattr(artist, attr, None))
        if uri:
            return uri
    return None


def playlist_cover_uri(playlist: Playlist | None) -> str | None:
    if playlist is None:
        return None
    for attr in ("cover_uri", "cover", "cover_without_text", "dummy_cover", "og_image", "image"):
        uri = _cover_uri_from(getattr(playlist, attr, None))
        if uri:
            return uri
    return None


def _album_type_info(album: Album | None) -> tuple[str, str]:
    """(нормализованный kind, подпись типа)."""
    if album is None:
        return "album", "Альбом"
    meta_type = (album.meta_type or "").lower()
    album_type = (album.type or "").lower()
    title = (album.title or "").lower()
    if "podcast" in meta_type or album_type == "podcast":
        return "podcast", "Подкаст"
    if "audiobook" in meta_type or "audiobook" in album_type or "аудиокниг" in title:
        return "audiobook", "Аудиокнига"
    if "book" in meta_type:
        return "audiobook", "Аудиокнига"
    if album_type == "single":
        return "album", "Сингл"
    if album_type == "compilation":
        return "album", "Сборник"
    if album_type == "podcast":
        return "podcast", "Подкаст"
    return "album", "Альбом"


def album_display_meta(album: Album | None) -> str:
    if album is None:
        return ""
    _, type_label = _album_type_info(album)
    parts: list[str] = [type_label]
    year = album.year or _year_from_date(album.release_date)
    if year:
        parts.append(str(year))
    if album.track_count:
        parts.append(f"{album.track_count} {tracks_word(album.track_count)}")
    return " · ".join(parts)


# --------------------------------------------------------------------------- TrackData
@dataclass(slots=True)
class TrackData:
    id: str
    title: str
    artists: str = ""
    album: str = ""
    album_id: str | None = None
    album_artist: str = ""
    cover_uri: str | None = None
    duration_ms: int = 0
    year: int | None = None
    genre: str = ""
    isrc: str = ""
    num: int = 0
    disc: int = 0
    track_total: int = 0
    disc_total: int = 0
    lyrics_available: bool = False
    available: bool = True
    explicit: bool = False
    kind: str = "track"  # track | episode | chapter
    album_type: str = "album"
    description: str = ""
    pub_date: str = ""
    preview_duration_ms: int = 0
    quality_hint: str = ""
    unavailable_reason: str = ""

    @property
    def duration_text(self) -> str:
        return format_duration(self.duration_ms)

    @property
    def is_episode(self) -> bool:
        return self.kind in ("episode", "chapter")

    @property
    def artist_for_path(self) -> str:
        return self.album_artist or self.artists

    @property
    def status_kind_label(self) -> str:
        return {"episode": "Эпизод", "chapter": "Глава"}.get(self.kind, "Трек")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TrackData":
        allowed = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in allowed})


def from_ym_track(
    track: Track,
    *,
    album: Album | None = None,
    number: int | None = None,
    disc: int | None = None,
    kind: str | None = None,
    album_track_count: int | None = None,
) -> TrackData:
    """Конвертирует модель yandex_music.Track в TrackData."""
    if album is None and track.albums:
        album = track.albums[0]
    album_kind, album_type_label = _album_type_info(album)

    artist_list = _names(track.artists) or _names(album.artists if album else None)
    artists = ", ".join(artist_list) or (track.ugc_artist_name or "Неизвестный исполнитель")
    album_artists = _join_names(album.artists if album else None, fallback=artists)

    track_number = number
    track_disc = disc
    if track.albums and track.albums[0].track_position:
        pos = track.albums[0].track_position
        if track_number is None:
            track_number = pos.index
        if track_disc is None:
            track_disc = pos.volume
    if track_number is None and track.meta_data is not None:
        track_number = track.meta_data.number
    if track_disc is None and track.meta_data is not None:
        track_disc = track.meta_data.volume

    year = None
    if album is not None:
        year = album.year or _year_from_date(album.release_date) or album.original_release_year
    if year is None and track.meta_data is not None:
        year = track.meta_data.year

    genre = (album.genre if album else None) or (track.meta_data.genre if track.meta_data else None) or ""

    if kind is None:
        if album_kind in ("podcast", "audiobook"):
            kind = "episode" if album_kind == "podcast" else "chapter"
        elif track.remember_position or track.podcast_episode_type:
            kind = "episode"
        else:
            kind = "track"

    cover = track.cover_uri or album_cover_uri(album)
    description = (track.short_description or (album.short_description if album else "") or "").strip()
    if album is not None and album.description and not description:
        description = album.description.strip()

    disc_total = len(album.volumes) if album is not None and album.volumes else 1
    total = album_track_count or (album.track_count if album is not None else 0) or 0

    available = track.available is not False and not track.error
    unavailable_reason = ""
    if not available:
        unavailable_reason = track.error or "Недоступен в вашем регионе"

    return TrackData(
        id=str(track.id),
        title=(track.title or track.filename or "Без названия").strip(),
        artists=artists,
        album=(album.title if album else "") or "",
        album_id=str(album.id) if album is not None and album.id is not None else None,
        album_artist=album_artists,
        cover_uri=cover,
        duration_ms=int(track.duration_ms or 0),
        year=int(year) if year else None,
        genre=genre,
        isrc=track.isrc or "",
        num=int(track_number or 0),
        disc=int(track_disc or 0),
        track_total=int(total),
        disc_total=int(disc_total),
        lyrics_available=bool(track.lyrics_available or track.lyrics_info),
        available=available,
        explicit=bool(track.explicit or (track.content_warning or "").lower() == "explicit"),
        kind=kind,
        album_type=album_kind if album_kind in ("podcast", "audiobook") else "album",
        description=description,
        pub_date=str(track.pub_date or (album.release_date if album else "") or ""),
        preview_duration_ms=int(track.preview_duration_ms or 0),
        unavailable_reason=unavailable_reason,
    )


# --------------------------------------------------------------------------- Browse items
@dataclass(slots=True)
class BrowseItem:
    kind: str  # album | artist | playlist | user | podcast | audiobook | track_list
    id: str
    title: str
    subtitle: str = ""
    meta: str = ""
    cover_uri: str | None = None
    tracks: list[TrackData] = field(default_factory=list)
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "BrowseItem":
        allowed = {f.name for f in fields(cls)}
        data = {k: v for k, v in data.items() if k in allowed}
        data["tracks"] = [TrackData.from_dict(t) for t in data.get("tracks", [])]
        data.setdefault("payload", {})
        return cls(**data)


def album_item(album: Album) -> BrowseItem:
    kind, type_label = _album_type_info(album)
    artists = _join_names(album.artists, fallback="")
    parts = [type_label]
    year = album.year or _year_from_date(album.release_date)
    if year:
        parts.append(str(year))
    if album.track_count:
        parts.append(f"{album.track_count} {tracks_word(album.track_count)}")
    return BrowseItem(
        kind=kind,
        id=str(album.id),
        title=album.title or "Без названия",
        subtitle=artists or ("Подкаст" if kind == "podcast" else ""),
        meta=" · ".join(parts),
        cover_uri=album_cover_uri(album),
        payload={"album_id": str(album.id), "meta_type": album.meta_type},
    )


def artist_item(artist: Artist) -> BrowseItem:
    genres = ", ".join((artist.genres or [])[:3])
    return BrowseItem(
        kind="artist",
        id=str(artist.id),
        title=artist.name or "Неизвестный артист",
        subtitle=genres or "Артист",
        meta="",
        cover_uri=artist_cover_uri(artist),
        payload={"artist_id": str(artist.id)},
    )


def playlist_item(playlist: Playlist) -> BrowseItem:
    owner = getattr(playlist, "owner", None)
    owner_name = ""
    if owner is not None:
        owner_name = owner.display_name or owner.full_name or owner.login or ""
    parts = ["Плейлист"]
    count = playlist.track_count or 0
    if count:
        parts.append(f"{count} {tracks_word(count)}")
    uid = playlist.uid if playlist.uid is not None else (owner.uid if owner else 0)
    return BrowseItem(
        kind="playlist",
        id=f"{uid}:{playlist.kind}",
        title=playlist.title or "Без названия",
        subtitle=owner_name,
        meta=" · ".join(parts),
        cover_uri=playlist_cover_uri(playlist),
        payload={"uid": uid, "kind": playlist.kind},
    )


def user_item(user: User) -> BrowseItem:
    name = user.display_name or user.full_name or user.name or user.login or f"Пользователь {user.uid}"
    login = f"@{user.login}" if user.login else ""
    return BrowseItem(
        kind="user",
        id=str(user.uid),
        title=name,
        subtitle=login or "Пользователь",
        meta="",
        cover_uri=None,
        payload={"uid": user.uid, "login": user.login},
    )


# --------------------------------------------------------------------------- Source result
@dataclass(slots=True)
class Section:
    key: str
    title: str
    kind: str = "items"  # items | tracks
    tracks: list[TrackData] = field(default_factory=list)
    items: list[BrowseItem] = field(default_factory=list)
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "title": self.title,
            "kind": self.kind,
            "tracks": [t.to_dict() for t in self.tracks],
            "items": [i.to_dict() for i in self.items],
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Section":
        return cls(
            key=data.get("key", ""),
            title=data.get("title", ""),
            kind=data.get("kind", "items"),
            tracks=[TrackData.from_dict(t) for t in data.get("tracks", [])],
            items=[BrowseItem.from_dict(i) for i in data.get("items", [])],
            note=data.get("note", ""),
        )


ActionCallback = Callable[[], Awaitable[None] | None]


@dataclass(slots=True)
class PageAction:
    label: str
    callback: ActionCallback
    primary: bool = False
    tooltip: str = ""
    key: str = ""


@dataclass(slots=True)
class SourceResult:
    title: str
    subtitle: str = ""
    cover_uri: str | None = None
    description: str = ""
    sections: list[Section] = field(default_factory=list)
    actions: list[PageAction] = field(default_factory=list)

    def to_cache_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "subtitle": self.subtitle,
            "cover_uri": self.cover_uri,
            "description": self.description,
            "sections": [s.to_dict() for s in self.sections],
        }

    @classmethod
    def from_cache_dict(cls, data: dict[str, Any]) -> "SourceResult":
        return cls(
            title=data.get("title", ""),
            subtitle=data.get("subtitle", ""),
            cover_uri=data.get("cover_uri"),
            description=data.get("description", ""),
            sections=[Section.from_dict(s) for s in data.get("sections", [])],
        )

    @property
    def tracks(self) -> list[TrackData]:
        out: list[TrackData] = []
        for section in self.sections:
            out.extend(section.tracks)
        return out

    @property
    def total_items(self) -> int:
        return sum(len(s.tracks) + len(s.items) for s in self.sections)


# --------------------------------------------------------------------------- Account
@dataclass(slots=True)
class AccountInfo:
    uid: int | None = None
    login: str = ""
    display_name: str = ""
    has_plus: bool = False
    region: str = ""
    region_code: str = ""
    subscription_end: str = ""

    @property
    def pretty_name(self) -> str:
        return self.display_name or self.login or "Аккаунт Яндекс.Музыки"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "AccountInfo":
        if not data:
            return cls()
        allowed = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in allowed})

    @classmethod
    def from_status(cls, status: Any) -> "AccountInfo":
        account = getattr(status, "account", None)
        plus = getattr(status, "plus", None)
        has_plus = bool(getattr(plus, "has_plus", False)) if plus is not None else False
        subscription = getattr(status, "subscription", None)
        sub_end = getattr(subscription, "end", "") if subscription is not None else ""
        if not has_plus and bool(getattr(status, "pretrial_active", False)):
            has_plus = True
        region_num = getattr(account, "region", None) if account else None
        region_code = getattr(account, "region_code", "") if account else ""
        region = region_code or (str(region_num) if region_num else "")
        return cls(
            uid=getattr(account, "uid", None) if account else None,
            login=getattr(account, "login", "") or "",
            display_name=(
                getattr(account, "display_name", None)
                or getattr(account, "full_name", None)
                or getattr(account, "first_name", None)
                or ""
            )
            if account
            else "",
            has_plus=has_plus,
            region=region or "",
            region_code=region_code or "",
            subscription_end=str(sub_end or ""),
        )


# --------------------------------------------------------------------------- misc
def clean_text(text: str | None) -> str:
    if not text:
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()


def human_date(timestamp: float | None) -> str:
    if not timestamp:
        return "—"
    try:
        return datetime.fromtimestamp(timestamp).strftime("%d.%m.%Y %H:%M")
    except (OverflowError, OSError, ValueError):
        return "—"
