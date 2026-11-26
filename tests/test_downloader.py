"""Скачивание: выбор качества, Range-докачка, FLAC encraw, ошибки сети/диска."""

from __future__ import annotations

import base64
import errno
import os
from pathlib import Path
from types import SimpleNamespace

import aiohttp
import pytest
import pytest_asyncio
from aiohttp import web
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from mutagen.id3 import ID3

import ymdownloader.downloader as downloader_module
from ymdownloader.cache import Cache
from ymdownloader.config import Config
from ymdownloader.covers import CoverStore
from ymdownloader.downloader import Downloader
from ymdownloader.errors import (
    DownloadPermanentError,
    DownloadTransientError,
    NoSpaceError,
    RateLimitedError,
    UnavailableError,
)
from ymdownloader.models import TrackData
from ymdownloader.naming import render_path

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


class ServerState:
    def __init__(self) -> None:
        self.payload = b""
        self.support_range = True
        self.ignore_range = False
        self.wrong_range = False
        self.status_override: int | None = None
        self.extra_headers: dict[str, str] = {}
        self.requests: list[str | None] = []


@pytest_asyncio.fixture
async def file_server():
    state = ServerState()

    async def handler(request: web.Request) -> web.StreamResponse:
        state.requests.append(request.headers.get("Range"))
        if state.status_override:
            return web.Response(status=state.status_override, headers=state.extra_headers)
        payload = state.payload
        range_header = request.headers.get("Range")
        if range_header and state.support_range and not state.ignore_range:
            start = int(range_header.split("=", 1)[1].split("-", 1)[0])
            if start >= len(payload):
                return web.Response(
                    status=416, headers={"Content-Range": f"bytes */{len(payload)}"}
                )
            served = 0 if state.wrong_range else start
            return web.Response(
                status=206,
                body=payload[served:],
                headers={
                    "Content-Range": f"bytes {served}-{len(payload) - 1}/{len(payload)}"
                },
            )
        return web.Response(status=200, body=payload)

    app = web.Application()
    app.router.add_get("/file", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    try:
        yield state, f"http://127.0.0.1:{port}/file"
    finally:
        await runner.cleanup()


class FakeDownloadInfo:
    def __init__(self, url: str, bitrate: int = 320, codec: str = "mp3", preview: bool = False):
        self.codec = codec
        self.bitrate_in_kbps = bitrate
        self.preview = preview
        self.url = url
        self.requested = False

    async def get_direct_link_async(self) -> str:
        self.requested = True
        return self.url


class FakeAPI:
    def __init__(
        self,
        url: str,
        *,
        has_plus: bool = True,
        file_info: object | Exception | None = None,
        bitrates: tuple[int, ...] = (192, 320),
    ) -> None:
        self.url = url
        self.has_plus = has_plus
        self._file_info = file_info
        self._bitrates = bitrates
        self.infos: list[FakeDownloadInfo] = []
        self.file_info_calls = 0

    async def track_download_infos(self, track_id: str):
        self.infos = [
            FakeDownloadInfo(self.url, bitrate=bitrate)
            for bitrate in reversed(self._bitrates)
        ]
        return self.infos

    async def track_file_info(self, track_id: str):
        self.file_info_calls += 1
        if isinstance(self._file_info, Exception):
            raise self._file_info
        return self._file_info

    async def cover_bytes(self, uri: str, size: str = "600x600"):
        return None

    async def track_lyrics(self, track_id: str, lrc: bool = True) -> str:
        return ""


class DummyControl:
    def check(self) -> None:
        pass

    def is_cancelled(self) -> bool:
        return False


@pytest.fixture
def cache(tmp_path: Path) -> Cache:
    store = Cache(tmp_path / "db.sqlite")
    yield store
    store.close()


@pytest.fixture
def downloader(config: Config, cache: Cache, tmp_path: Path):
    store = CoverStore(tmp_path / "covers")
    holder: dict[str, FakeAPI] = {}
    instance = Downloader(lambda: holder.get("api"), config, cache, store)
    return instance, holder


def _part_for(config: Config, track: TrackData, extension: str = ".mp3") -> tuple[Path, Path]:
    dest = render_path(config.path_template, track, extension, config.download_dir)
    part = dest.with_name(f"{dest.stem}.part{dest.suffix}")
    return dest, part


@pytest.mark.asyncio
async def test_download_mp3_writes_file_and_history(
    downloader, file_server, config: Config, cache: Cache, track: TrackData
) -> None:
    instance, holder = downloader
    state, url = file_server
    state.payload = b"0123456789" * 1000
    api = FakeAPI(url)
    holder["api"] = api
    events: list[tuple[int, int, float]] = []

    result = await instance.download(
        track, "mp3_320", DummyControl(), lambda *args: events.append(args)
    )
    await instance.close()

    assert result.status == "done"
    assert result.path is not None and result.path.exists()
    assert result.path.read_bytes() == state.payload
    assert result.size == len(state.payload)
    assert "320" in result.quality
    assert state.requests == [None]
    assert events and events[-1][0] == len(state.payload)

    history = cache.history_get(track.id)
    assert history is not None
    assert Path(history.path) == result.path
    assert history.quality == result.quality


@pytest.mark.asyncio
async def test_flac_fallback_uses_mp3_320(
    downloader, file_server, track: TrackData
) -> None:
    instance, holder = downloader
    state, url = file_server
    state.payload = b"abc"
    holder["api"] = FakeAPI(url, has_plus=False)

    choice = await instance.choose_quality(track, "flac")
    await instance.close()

    assert choice.kind == "mp3"
    assert choice.bitrate == 320
    assert "320" in choice.label
    assert "FLAC" in choice.note
    assert holder["api"].infos[0].requested or holder["api"].infos[1].requested


@pytest.mark.asyncio
async def test_flac_without_lossless_file_also_falls_back_to_320(
    downloader, file_server, track: TrackData
) -> None:
    instance, holder = downloader
    state, url = file_server
    state.payload = b"abc"
    holder["api"] = FakeAPI(url, has_plus=True, file_info=None)

    choice = await instance.choose_quality(track, "flac")
    await instance.close()

    assert choice.kind == "mp3"
    assert choice.bitrate == 320
    assert "FLAC" in choice.note


@pytest.mark.asyncio
async def test_lossless_request_with_mp3_file_info_falls_back_to_mp3(
    downloader, file_server, track: TrackData
) -> None:
    """API под видом lossless вернул download_info с codec=mp3 — берём MP3-ветку."""
    instance, holder = downloader
    state, url = file_server
    download = SimpleNamespace(
        url=url, codec="mp3", bitrate=320, transport="encraw", key="00" * 16
    )
    api = FakeAPI(url, has_plus=True, file_info=SimpleNamespace(download_info=download))
    holder["api"] = api

    choice = await instance.choose_quality(track, "flac")
    await instance.close()

    assert choice.kind == "mp3"
    assert choice.extension == ".mp3"
    assert choice.bitrate == 320
    assert "FLAC" in choice.note
    assert api.infos and any(info.requested for info in api.infos)


@pytest.mark.asyncio
async def test_mislabeled_flac_stream_saved_as_tagged_mp3(
    downloader, file_server, track: TrackData
) -> None:
    """Если поток оказался MP3, файл получает .mp3, теги и встроенную обложку."""
    instance, holder = downloader
    state, url = file_server
    # Валидный MPEG frame sync + данные; mutagen сможет записать ID3.
    state.payload = b"\xff\xfb\x90\x64" + b"\x00" * 2048
    download = SimpleNamespace(
        url=url, codec="flac", bitrate=1411, transport="raw", key=None
    )
    api = FakeAPI(url, has_plus=True, file_info=SimpleNamespace(download_info=download))

    async def cover_bytes(uri: str, size: str = "600x600") -> bytes:
        return _PNG

    api.cover_bytes = cover_bytes
    holder["api"] = api
    track.cover_uri = "cover"
    instance.config.embed_tags = True
    instance.config.save_cover = True

    result = await instance.download(track, "flac", DummyControl(), lambda *a: None)
    await instance.close()

    assert result.status == "done"
    assert result.path is not None
    assert result.path.suffix == ".mp3"
    assert result.path.exists()
    assert "MP3" in result.quality
    assert "FLAC" in result.note
    assert (result.path.parent / "cover.png").read_bytes() == _PNG

    tags = ID3(result.path)
    pictures = tags.getall("APIC")
    assert len(pictures) == 1
    assert pictures[0].mime == "image/png"
    assert pictures[0].data == _PNG


@pytest.mark.asyncio
async def test_mislabeled_history_triggers_redownload_and_removes_old_file(
    downloader, file_server, config: Config, track: TrackData, cache: Cache
) -> None:
    """История с неверно расширением: повторная загрузка перезаписывает файл, а старый .flac удаляется."""
    instance, holder = downloader
    state, url = file_server
    # Создаём mislabeled history: файл с расширением .flac, но данные — MP3.
    mislabeled_path = Path(config.download_dir) / "mislabeled.flac"
    Path(config.download_dir).mkdir(parents=True, exist_ok=True)
    mislabeled_path.write_bytes(b"\xff\xfb\x90\x64" + b"\x00" * 2048)
    cache.history_add(track, str(mislabeled_path), "flac", 0)

    api = FakeAPI(url, has_plus=True, file_info=SimpleNamespace(download_info=SimpleNamespace(
        url=url, codec="mp3", bitrate=1411, transport="raw", key=None
    )))
    async def _cover_bytes(uri, size):
        return _PNG
    api.cover_bytes = _cover_bytes
    holder["api"] = api
    track.cover_uri = "cover"
    instance.config.embed_tags = True
    instance.config.save_cover = True

    result = await instance.download(track, "flac", DummyControl(), lambda *a: None)
    await instance.close()

    assert result.status == "done"
    assert result.path is not None
    assert result.path.suffix == ".mp3"
    assert result.path.exists()
    assert "MP3" in result.quality
    assert "FLAC" in result.note
    assert (result.path.parent / "cover.png").read_bytes() == _PNG

    tags = ID3(result.path)
    pictures = tags.getall("APIC")
    assert len(pictures) == 1
    assert pictures[0].mime == "image/png"
    assert pictures[0].data == _PNG

    # Старый .flac должен быть удалён
    assert not mislabeled_path.exists()


@pytest.mark.asyncio
async def test_skip_existing_rechecked_after_format_change(
    downloader, file_server, config: Config, track: TrackData, cache: Cache
) -> None:
    """При уточнении формата после сниффа проверка пропуска повторяется.

    Раньше путь пересчитывался без повторной проверки skip-existing, и
    существующий X.mp3 молча перезаписывался задачей, запросившей FLAC,
    для которой Яндекс в итоге отдал MP3.
    """
    instance, holder = downloader
    state, url = file_server
    instance.config.skip_existing = True

    # Существующий файл по финальному MP3-путю.
    mp3_dest = render_path(
        instance.config.path_template, track, ".mp3", instance.config.download_dir
    )
    mp3_dest.parent.mkdir(parents=True, exist_ok=True)
    mp3_dest.write_bytes(b"\xff\xfb\x90\x64" + b"\x00" * 512)

    # Сервер отдаёт MP3-байты на FLAC-запрос.
    state.payload = b"\xff\xfb\x90\x64" + b"\x00" * 2048
    file_info = SimpleNamespace(
        download_info=SimpleNamespace(
            url=url, codec="flac", bitrate=1411, transport="raw", key=None
        )
    )
    holder["api"] = FakeAPI(url, has_plus=True, file_info=file_info)

    result = await instance.download(track, "flac", DummyControl(), lambda *a: None)
    await instance.close()

    assert result.status == "skipped"
    assert result.path == mp3_dest
    assert mp3_dest.read_bytes() == b"\xff\xfb\x90\x64" + b"\x00" * 512


@pytest.mark.asyncio
async def test_external_mislabeled_file_not_deleted_after_redownload(
    downloader, file_server, config: Config, track: TrackData, cache: Cache, tmp_path
) -> None:
    """Файл за пределами каталога загрузок не должен удаляться при повторной загрузке."""
    instance, holder = downloader
    state, url = file_server
    # Создаём mislabeled history: файл с расширением .flac, но данные — MP3.
    # Путь находится за пределами download_dir (вне каталога загрузок файлы
    # не удаляются никогда) и живёт в tmp_path теста.
    external_dir = tmp_path / "external"
    external_dir.mkdir()
    external_path = external_dir / "external_mislabeled.flac"
    external_path.write_bytes(b"\xff\xfb\x90\x64" + b"\x00" * 2048)
    cache.history_add(track, str(external_path), "flac", 0)

    file_info = SimpleNamespace(
        download_info=SimpleNamespace(
            url=url, codec="mp3", bitrate=1411, transport="raw", key=None
        )
    )
    api = FakeAPI(url, has_plus=True, file_info=file_info)
    async def _cover_bytes(uri, size):
        return _PNG
    api.cover_bytes = _cover_bytes
    holder["api"] = api
    track.cover_uri = "cover"
    instance.config.embed_tags = True
    instance.config.save_cover = True

    result = await instance.download(track, "flac", DummyControl(), lambda *a: None)
    await instance.close()

    assert result.status == "done"
    assert result.path is not None
    assert result.path.exists()
    assert "MP3" in result.quality

    # Внешний mislabeled файл должен остаться нетронутым
    assert external_path.exists()


@pytest.mark.asyncio
async def test_metadata_error_does_not_lose_audio(
    downloader, file_server, track: TrackData, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Ошибка обработки метаданных не приводит к потере скачанного аудиофайла."""
    instance, holder = downloader
    state, url = file_server
    state.payload = b"\xff\xfb\x90\x64" + b"\x00" * 512
    holder["api"] = FakeAPI(url)
    instance.config.embed_tags = True
    track.cover_uri = "cover"

    def failing_embed_tags(*args, **kwargs):
        raise RuntimeError("metadata boom")

    monkeypatch.setattr(downloader_module, "embed_tags", failing_embed_tags)

    result = await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)
    await instance.close()

    assert result.status == "done"
    assert result.path is not None
    assert result.path.exists()
    assert result.path.read_bytes() == state.payload


@pytest.mark.asyncio
async def test_part_file_renamed_to_final_name(
    downloader, file_server, config: Config, track: TrackData
) -> None:
    """Временный .part переименовывается в итоговый файл после успешной загрузки."""
    instance, holder = downloader
    state, url = file_server
    state.payload = b"final audio data" * 10
    holder["api"] = FakeAPI(url)

    dest, part = _part_for(config, track)

    result = await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)
    await instance.close()

    assert result.status == "done"
    assert dest.exists()
    assert dest.read_bytes() == state.payload
    assert not part.exists()


@pytest.mark.asyncio
async def test_lyrics_written_under_final_name(
    downloader, file_server, track: TrackData
) -> None:
    """Текст песни не остаётся с именем .part.txt после переименования."""
    instance, holder = downloader
    state, url = file_server
    state.payload = b"\xff\xfb\x90\x64" + b"\x00" * 512
    api = FakeAPI(url)

    async def track_lyrics(track_id: str, lrc: bool = True) -> str:
        return "[00:00.00]Первая строка"

    api.track_lyrics = track_lyrics
    holder["api"] = api
    track.lyrics_available = True
    instance.config.save_lyrics = True

    result = await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)
    await instance.close()

    assert result.path is not None
    assert result.path.with_suffix(".lrc").exists()
    assert not list(result.path.parent.glob("*.part.*"))


@pytest.mark.asyncio
async def test_requested_mp3_192_stays_192(downloader, file_server, track: TrackData) -> None:
    instance, holder = downloader
    state, url = file_server
    state.payload = b"abc"
    holder["api"] = FakeAPI(url)

    choice = await instance.choose_quality(track, "mp3_192")
    await instance.close()

    assert choice.kind == "mp3"
    assert choice.bitrate == 192


@pytest.mark.asyncio
async def test_range_resume_appends_to_part(
    downloader, file_server, config: Config, track: TrackData
) -> None:
    instance, holder = downloader
    state, url = file_server
    state.payload = b"A" * 4000 + b"B" * 6000
    holder["api"] = FakeAPI(url)

    dest, part = _part_for(config, track)
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(state.payload[:4000])

    result = await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)
    await instance.close()

    assert result.status == "done"
    assert state.requests == ["bytes=4000-"]
    assert dest.read_bytes() == state.payload
    assert not part.exists()


@pytest.mark.asyncio
async def test_server_ignoring_range_restarts_part(
    downloader, file_server, config: Config, track: TrackData
) -> None:
    instance, holder = downloader
    state, url = file_server
    state.payload = b"fresh content" * 100
    state.ignore_range = True
    holder["api"] = FakeAPI(url)

    dest, part = _part_for(config, track)
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(b"garbage" * 100)

    result = await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)
    await instance.close()

    assert result.status == "done"
    assert state.requests == ["bytes=700-"]
    assert dest.read_bytes() == state.payload


@pytest.mark.asyncio
async def test_wrong_content_range_start_is_rejected(
    downloader, file_server, config: Config, track: TrackData
) -> None:
    instance, holder = downloader
    state, url = file_server
    state.payload = b"Z" * 5000
    state.wrong_range = True
    holder["api"] = FakeAPI(url)

    dest, part = _part_for(config, track)
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(state.payload[:1000])

    with pytest.raises(DownloadTransientError, match="неверный диапазон"):
        await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)
    assert not part.exists()

    state.wrong_range = False
    result = await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)
    await instance.close()
    assert result.status == "done"
    assert dest.read_bytes() == state.payload


@pytest.mark.asyncio
async def test_416_with_complete_part_finalizes(
    downloader, file_server, config: Config, track: TrackData
) -> None:
    instance, holder = downloader
    state, url = file_server
    state.payload = b"Q" * 777
    holder["api"] = FakeAPI(url)

    dest, part = _part_for(config, track)
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(state.payload)

    result = await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)
    await instance.close()

    assert result.status == "done"
    assert dest.read_bytes() == state.payload
    assert state.requests == ["bytes=777-"]


@pytest.mark.asyncio
async def test_encrypted_flac_is_decrypted(
    downloader, file_server, config: Config, track: TrackData
) -> None:
    instance, holder = downloader
    state, url = file_server
    plaintext = os.urandom(70_000)
    key = os.urandom(32)
    encryptor = Cipher(algorithms.AES(key), modes.CTR(b"\x00" * 16)).encryptor()
    state.payload = encryptor.update(plaintext) + encryptor.finalize()
    download = SimpleNamespace(
        url=url, codec="flac", bitrate=1411, transport="encraw", key=key.hex()
    )
    holder["api"] = FakeAPI(url, has_plus=True, file_info=SimpleNamespace(download_info=download))

    result = await instance.download(track, "flac", DummyControl(), lambda *a: None)
    await instance.close()

    assert result.status == "done"
    assert result.path is not None and result.path.suffix == ".flac"
    assert result.path.read_bytes() == plaintext


@pytest.mark.asyncio
async def test_encrypted_flac_resume_seeks_keystream(
    downloader, file_server, config: Config, track: TrackData
) -> None:
    instance, holder = downloader
    state, url = file_server
    plaintext = os.urandom(60_000)
    key = os.urandom(32)
    encryptor = Cipher(algorithms.AES(key), modes.CTR(b"\x00" * 16)).encryptor()
    ciphertext = encryptor.update(plaintext) + encryptor.finalize()
    state.payload = ciphertext
    download = SimpleNamespace(
        url=url, codec="flac", bitrate=1411, transport="encraw", key=key.hex()
    )
    holder["api"] = FakeAPI(url, has_plus=True, file_info=SimpleNamespace(download_info=download))

    dest, part = _part_for(config, track, ".flac")
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(plaintext[:5003])

    result = await instance.download(track, "flac", DummyControl(), lambda *a: None)
    await instance.close()

    assert state.requests == ["bytes=5003-"]
    assert result.status == "done"
    assert dest.read_bytes() == plaintext


@pytest.mark.asyncio
async def test_http_error_mapping(downloader, file_server, track: TrackData) -> None:
    instance, holder = downloader
    state, url = file_server
    state.payload = b"x"
    holder["api"] = FakeAPI(url)

    state.status_override = 429
    state.extra_headers = {"Retry-After": "7"}
    with pytest.raises(RateLimitedError) as limited:
        await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)
    assert limited.value.retry_after == 7

    state.status_override = 403
    state.extra_headers = {}
    with pytest.raises(DownloadTransientError, match="истекла"):
        await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)

    state.status_override = 404
    with pytest.raises(UnavailableError):
        await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)

    await instance.close()


@pytest.mark.asyncio
async def test_unavailable_track_skips_network(downloader, file_server, track: TrackData) -> None:
    instance, holder = downloader
    state, url = file_server
    holder["api"] = FakeAPI(url)
    track.available = False
    track.unavailable_reason = "Нет в регионе"

    result = await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)
    await instance.close()

    assert result.status == "unavailable"
    assert result.note == "Нет в регионе"
    assert state.requests == []


@pytest.mark.asyncio
async def test_skip_existing_file(downloader, file_server, config: Config, track: TrackData) -> None:
    instance, holder = downloader
    state, url = file_server
    holder["api"] = FakeAPI(url)
    dest, _ = _part_for(config, track)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(b"already here")

    result = await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)
    await instance.close()

    assert result.status == "skipped"
    assert result.path == dest
    assert state.requests == []


@pytest.mark.asyncio
async def test_no_space_is_detected_before_download(
    downloader, file_server, track: TrackData, monkeypatch: pytest.MonkeyPatch
) -> None:
    instance, holder = downloader
    state, url = file_server
    holder["api"] = FakeAPI(url)
    monkeypatch.setattr(
        downloader_module.shutil,
        "disk_usage",
        lambda path: SimpleNamespace(total=1, used=1, free=0),
    )

    with pytest.raises(NoSpaceError):
        await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)
    await instance.close()
    assert state.requests == []


@pytest.mark.asyncio
async def test_write_enospc_maps_to_no_space(
    downloader, file_server, track: TrackData, monkeypatch: pytest.MonkeyPatch
) -> None:
    instance, holder = downloader
    state, url = file_server
    state.payload = b"x" * 1024
    holder["api"] = FakeAPI(url)

    def fail_open(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr("aiofiles.open", fail_open)
    with pytest.raises(NoSpaceError):
        await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)
    await instance.close()


@pytest.mark.asyncio
async def test_no_mp3_info_is_permanent_error(downloader, file_server, track: TrackData) -> None:
    instance, holder = downloader
    state, url = file_server
    holder["api"] = FakeAPI(url, bitrates=())
    with pytest.raises(DownloadPermanentError, match="MP3"):
        await instance.download(track, "mp3_320", DummyControl(), lambda *a: None)
    await instance.close()
