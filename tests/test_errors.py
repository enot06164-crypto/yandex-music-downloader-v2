"""Классификация ошибок: понятные сообщения без трейсбеков."""

from __future__ import annotations

import errno

import aiohttp
import pytest
from yandex_music.exceptions import (
    BadRequestError,
    NetworkError as YmNetworkError,
    NotFoundError,
    UnauthorizedError,
)

from ymdownloader.errors import (
    AccessDeniedError,
    ApiChangedError,
    AuthExpiredError,
    DownloadPermanentError,
    DownloadTransientError,
    NoNetworkError,
    NoPlusError,
    NoSpaceError,
    RateLimitedError,
    UnavailableError,
    UserError,
    describe_error,
    translate_api_error,
)


def _response_error(status: int, headers: dict[str, str] | None = None) -> aiohttp.ClientResponseError:
    request_info = aiohttp.RequestInfo(
        url="https://example.invalid/file",
        method="GET",
        headers={},
        real_url="https://example.invalid/file",
    )
    return aiohttp.ClientResponseError(
        request_info=request_info,
        history=(),
        status=status,
        message="error",
        headers=headers or {},
    )


def test_existing_user_error_passthrough() -> None:
    error = NoPlusError()
    assert translate_api_error(error) is error


def test_yandex_music_errors() -> None:
    assert isinstance(translate_api_error(UnauthorizedError("401")), AuthExpiredError)
    assert isinstance(translate_api_error(NotFoundError("404")), UnavailableError)
    assert isinstance(translate_api_error(BadRequestError("captcha required")), AccessDeniedError)


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, AuthExpiredError),
        (403, DownloadTransientError),
        (404, UnavailableError),
        (429, RateLimitedError),
        (500, DownloadTransientError),
        (502, DownloadTransientError),
        (400, DownloadPermanentError),
    ],
)
def test_http_download_errors(status: int, expected: type[UserError]) -> None:
    assert isinstance(translate_api_error(_response_error(status)), expected)


def test_retry_after_header() -> None:
    error = translate_api_error(_response_error(429, {"Retry-After": "17"}))
    assert isinstance(error, RateLimitedError)
    assert error.retry_after == 17


def test_network_errors() -> None:
    limited = translate_api_error(YmNetworkError("response failed (429)"))
    assert isinstance(limited, RateLimitedError)

    server = translate_api_error(YmNetworkError("response failed (503)"))
    assert isinstance(server, NoNetworkError)
    assert server.transient

    offline = translate_api_error(YmNetworkError("connection reset"))
    assert isinstance(offline, NoNetworkError)
    assert offline.transient


def test_os_errors() -> None:
    no_space = OSError(errno.ENOSPC, "No space left on device")
    assert isinstance(translate_api_error(no_space), NoSpaceError)

    denied = OSError(errno.EACCES, "Permission denied")
    result = translate_api_error(denied)
    assert isinstance(result, UserError)
    assert "Permission denied" in result.message


def test_unknown_error_is_generic_without_traceback() -> None:
    result = translate_api_error(RuntimeError("secret stack"))
    assert isinstance(result, UserError)
    assert result.message == "Не удалось выполнить операцию. Подробности записаны в лог."
    assert "Traceback" not in describe_error(ValueError("boom"))
