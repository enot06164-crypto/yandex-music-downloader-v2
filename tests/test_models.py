"""Извлечение обложек из моделей API (обычные и мозаичные)."""

from __future__ import annotations

from types import SimpleNamespace

from ymdownloader.models import (
    album_cover_uri,
    artist_cover_uri,
    playlist_cover_uri,
    playlist_item,
)


def test_playlist_cover_from_mosaic_items_uri() -> None:
    playlist = SimpleNamespace(
        uid=1,
        kind=2,
        title="Плейлист",
        track_count=3,
        owner=None,
        cover=SimpleNamespace(
            uri=None,
            items_uri=["avatars.yandex.net/get-music-content/1/mosaic/%%", "other"],
        ),
    )
    assert (
        playlist_cover_uri(playlist)
        == "avatars.yandex.net/get-music-content/1/mosaic/%%"
    )


def test_playlist_cover_from_dict() -> None:
    playlist = SimpleNamespace(
        cover={"type": "mosaic", "items_uri": ["avatars.yandex.net/a/%%"]}
    )
    assert playlist_cover_uri(playlist) == "avatars.yandex.net/a/%%"


def test_playlist_cover_from_plain_uri() -> None:
    playlist = SimpleNamespace(cover=SimpleNamespace(uri="avatars.yandex.net/b/%%"))
    assert playlist_cover_uri(playlist) == "avatars.yandex.net/b/%%"


def test_playlist_cover_without_text_fallback() -> None:
    playlist = SimpleNamespace(
        cover=None,
        cover_without_text=SimpleNamespace(
            uri=None, items_uri=["avatars.yandex.net/c/%%"]
        ),
    )
    assert playlist_cover_uri(playlist) == "avatars.yandex.net/c/%%"


def test_playlist_cover_og_image_fallback() -> None:
    playlist = SimpleNamespace(cover=None, og_image="https://example.com/cover.jpg")
    assert playlist_cover_uri(playlist) == "https://example.com/cover.jpg"


def test_playlist_cover_missing() -> None:
    assert playlist_cover_uri(SimpleNamespace(cover=None)) is None
    assert playlist_cover_uri(None) is None


def test_album_cover_from_mosaic() -> None:
    album = SimpleNamespace(
        cover=SimpleNamespace(uri=None, items_uri=["avatars.yandex.net/d/%%"])
    )
    assert album_cover_uri(album) == "avatars.yandex.net/d/%%"


def test_artist_cover_og_image() -> None:
    artist = SimpleNamespace(cover=None, og_image="https://example.com/artist.jpg")
    assert artist_cover_uri(artist) == "https://example.com/artist.jpg"


def test_playlist_item_keeps_mosaic_cover() -> None:
    playlist = SimpleNamespace(
        uid=10,
        kind=20,
        title="Мой плейлист",
        track_count=1,
        owner=SimpleNamespace(display_name="Я", full_name=None, login=None, uid=10),
        cover=SimpleNamespace(uri=None, items_uri=["avatars.yandex.net/e/%%"]),
    )
    item = playlist_item(playlist)
    assert item.kind == "playlist"
    assert item.cover_uri == "avatars.yandex.net/e/%%"
