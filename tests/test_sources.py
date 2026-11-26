"""Обложки специальных разделов: «Мне нравится»."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from ymdownloader.models import BrowseItem, TrackData
from ymdownloader.sources import LikesSource


class _Api:
    def __init__(self, playlist=None, uid: int | None = 5, fail: bool = False):
        self.uid = uid
        self._playlist = playlist
        self._fail = fail

    async def playlist(self, uid, kind):
        assert (uid, kind) == (5, 3)
        if self._fail:
            raise RuntimeError("no playlist")
        return self._playlist


def _source(api: _Api) -> LikesSource:
    ctx = SimpleNamespace(api=api, cache=None, config=SimpleNamespace(cache_ttl_seconds=0))
    return LikesSource(ctx)


TRACKS = [TrackData(id="1", title="Трек", cover_uri="avatars.yandex.net/track/%%")]
ALBUMS = [BrowseItem(kind="album", id="9", title="Альбом", cover_uri="avatars.yandex.net/album/%%")]


def test_likes_cover_from_special_playlist() -> None:
    playlist = SimpleNamespace(
        cover=SimpleNamespace(uri=None, items_uri=["avatars.yandex.net/likes/%%"])
    )
    source = _source(_Api(playlist=playlist))
    assert asyncio.run(source._likes_cover(TRACKS, ALBUMS)) == "avatars.yandex.net/likes/%%"


def test_likes_cover_falls_back_to_album_then_track() -> None:
    source = _source(_Api(fail=True))
    assert asyncio.run(source._likes_cover(TRACKS, ALBUMS)) == "avatars.yandex.net/album/%%"
    assert asyncio.run(source._likes_cover(TRACKS, [])) == "avatars.yandex.net/track/%%"
    assert asyncio.run(source._likes_cover([], [])) is None


def test_likes_cover_without_uid_uses_fallback() -> None:
    source = _source(_Api(uid=None))
    assert asyncio.run(source._likes_cover(TRACKS, ALBUMS)) == "avatars.yandex.net/album/%%"
