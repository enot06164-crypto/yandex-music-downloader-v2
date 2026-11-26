"""Обёртка API: 401 против 403, повторы и кэш качества."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from yandex_music.exceptions import NetworkError as YmNetworkError
from yandex_music.exceptions import UnauthorizedError

import ymdownloader.ym_api as ym_api_module
from ymdownloader.cache import Cache
from ymdownloader.config import Config
from ymdownloader.errors import (
    AccessDeniedError,
    AuthExpiredError,
    NoNetworkError,
)
from ymdownloader.models import AccountInfo
from ymdownloader.ym_api import YandexAPI


class FakeClient:
    def __init__(self) -> None:
        self.status_calls = 0
        self.download_info_calls = 0
        self.file_info_calls = 0
        self.account_status_result: object | Exception = None
        self.download_infos: list[object] = []
        self.file_info: object | Exception | None = None

    async def account_status(self):
        self.status_calls += 1
        if isinstance(self.account_status_result, Exception):
            raise self.account_status_result
        return self.account_status_result

    async def tracks_download_info(self, track_id, *args, **kwargs):
        self.download_info_calls += 1
        return self.download_infos

    async def tracks_file_info(self, *args, **kwargs):
        self.file_info_calls += 1
        if isinstance(self.file_info, Exception):
            raise self.file_info
        return self.file_info


@pytest.fixture
def cache(tmp_path) -> Cache:
    store = Cache(tmp_path / "db.sqlite")
    yield store
    store.close()


@pytest.fixture
def api(config: Config, cache: Cache) -> YandexAPI:
    instance = YandexAPI("token", config, cache)
    instance._client = FakeClient()
    instance._connected = True
    return instance


def _status() -> SimpleNamespace:
    return SimpleNamespace(
        account=SimpleNamespace(uid=1, login="user", display_name="Пользователь", region=1, region_code="RU"),
        plus=SimpleNamespace(has_plus=True),
        subscription=None,
        pretrial_active=False,
    )


@pytest.mark.asyncio
async def test_401_clears_auth(api: YandexAPI) -> None:
    lost: list[bool] = []
    api.on_auth_lost = lambda: lost.append(True)
    api._client.account_status_result = UnauthorizedError("Unauthorized (401)")

    result = await api._unauthorized_error(UnauthorizedError("Unauthorized (401)"))

    assert isinstance(result, AuthExpiredError)
    assert lost == [True]
    assert api._auth_lost_fired


@pytest.mark.asyncio
async def test_403_with_live_token_is_access_denied(api: YandexAPI) -> None:
    lost: list[bool] = []
    api.on_auth_lost = lambda: lost.append(True)
    api._client.account_status_result = _status()

    result = await api._unauthorized_error(UnauthorizedError("Forbidden (403)"))

    assert isinstance(result, AccessDeniedError)
    assert "Плюс" in result.message
    assert lost == []
    assert api.account.has_plus is True


@pytest.mark.asyncio
async def test_403_with_token_expired_message(api: YandexAPI) -> None:
    lost: list[bool] = []
    api.on_auth_lost = lambda: lost.append(True)
    api._client.account_status_result = _status()

    result = await api._unauthorized_error(UnauthorizedError("token expired"))

    assert isinstance(result, AuthExpiredError)
    assert lost == [True]


@pytest.mark.asyncio
async def test_403_without_network_is_transient(api: YandexAPI) -> None:
    api._client.account_status_result = YmNetworkError("connection reset")
    result = await api._unauthorized_error(UnauthorizedError("Forbidden (403)"))
    assert isinstance(result, NoNetworkError)
    assert result.transient


@pytest.mark.asyncio
async def test_request_retries_429(api: YandexAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    async def operation():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise YmNetworkError("response failed (429)")
        return "ok"

    async def no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(ym_api_module.asyncio, "sleep", no_sleep)
    assert await api._call(operation) == "ok"
    assert calls == 2


@pytest.mark.asyncio
async def test_request_retries_5xx_then_fails(api: YandexAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    async def operation():
        nonlocal calls
        calls += 1
        raise YmNetworkError("response failed (503)")

    async def no_sleep(_delay: float) -> None:
        return None

    monkeypatch.setattr(ym_api_module.asyncio, "sleep", no_sleep)
    with pytest.raises(NoNetworkError):
        await api._call(operation)
    assert calls == 3


@pytest.mark.asyncio
async def test_unauthorized_is_not_retried(api: YandexAPI) -> None:
    calls = 0
    api._client.account_status_result = _status()

    async def operation():
        nonlocal calls
        calls += 1
        raise UnauthorizedError("Forbidden (403)")

    with pytest.raises(AccessDeniedError):
        await api._call(operation)
    assert calls == 1


@pytest.mark.asyncio
async def test_quality_details_without_plus(api: YandexAPI) -> None:
    client: FakeClient = api._client
    client.download_infos = [
        SimpleNamespace(codec="mp3", bitrate_in_kbps=192, preview=False),
        SimpleNamespace(codec="mp3", bitrate_in_kbps=320, preview=False),
        SimpleNamespace(codec="mp3", bitrate_in_kbps=320, preview=False),
    ]
    api.account = AccountInfo(has_plus=False)

    data = await api.quality_details("42")

    assert data["has_lossless"] is False
    labels = [item["label"] for item in data["items"]]
    assert labels[0] == "MP3 · 320"
    assert labels[-1] == "FLAC · нужен Плюс"
    assert data["items"][-1]["available"] is False
    assert labels.count("MP3 · 320") == 1
    assert client.download_info_calls == 1

    # Повторный вызов обслуживается кэшем.
    again = await api.quality_details("42")
    assert again == data
    assert client.download_info_calls == 1


@pytest.mark.asyncio
async def test_quality_details_with_plus_lossless(api: YandexAPI) -> None:
    client: FakeClient = api._client
    client.download_infos = [
        SimpleNamespace(codec="mp3", bitrate_in_kbps=320, preview=False),
        SimpleNamespace(codec="aac", bitrate_in_kbps=192, preview=True),
    ]
    client.file_info = SimpleNamespace(download_info=SimpleNamespace(bitrate=1411))
    api.account = AccountInfo(has_plus=True)

    data = await api.quality_details("43")

    assert data["has_lossless"] is True
    assert data["lossless_available"] is True
    assert data["items"][0]["codec"] == "flac"
    assert data["items"][0]["label"] == "FLAC · lossless"
    assert any("превью" in item["label"] for item in data["items"])


def test_schema_mismatch_is_logged_not_raised(api: YandexAPI) -> None:
    class Mismatch:
        def describe(self) -> str:
            return "changed field"

    api._schema_mismatch(Mismatch())
    assert api.schema_warnings == 1
