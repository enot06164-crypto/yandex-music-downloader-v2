"""Понятные пользователю ошибки и их классификация.

Ни одно сообщение отсюда не содержит трейсбеков: трейсбеки идут в лог.
"""

from __future__ import annotations

import asyncio
import errno
import logging
import re
from typing import NoReturn

import aiohttp
from yandex_music.exceptions import (
    BadRequestError,
    DeviceAuthError,
    InvalidBitrateError,
    NetworkError as YmNetworkError,
    NotFoundError,
    SchemaMismatchError,
    TimedOutError,
    UnauthorizedError,
    YandexMusicError,
)

log = logging.getLogger(__name__)


class UserError(Exception):
    """Ошибка с готовым для показа сообщением."""

    def __init__(self, message: str, *, transient: bool = False):
        super().__init__(message)
        self.message = message
        self.transient = transient

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.message


class AuthExpiredError(UserError):
    def __init__(self, message: str = "Сессия Яндекс.Музыки истекла. Войдите в аккаунт заново."):
        super().__init__(message)


class AccessDeniedError(UserError):
    def __init__(self, message: str = "Яндекс.Музыка отклонила запрос. Проверьте аккаунт и попробуйте ещё раз."):
        super().__init__(message)


class UnavailableError(UserError):
    def __init__(
        self,
        message: str = "Трек или альбом недоступен в вашем регионе либо был удалён из Яндекс.Музыки.",
    ):
        super().__init__(message)


class NoPlusError(UserError):
    def __init__(self, message: str = "Для этого действия нужна подписка Яндекс Плюс."):
        super().__init__(message)


class RateLimitedError(UserError):
    def __init__(self, message: str = "Слишком много запросов. Подождите немного и повторите.", retry_after: float = 5.0):
        super().__init__(message, transient=True)
        self.retry_after = retry_after


class NoNetworkError(UserError):
    def __init__(self, message: str = "Нет соединения с интернетом или сервер не отвечает."):
        super().__init__(message, transient=True)


class NoSpaceError(UserError):
    def __init__(self, message: str = "Недостаточно свободного места на диске."):
        super().__init__(message)


class ApiChangedError(UserError):
    def __init__(
        self,
        message: str = "Схема API Яндекс.Музыки изменилась. Обновите приложение — подробности есть в логе.",
    ):
        super().__init__(message)


class TemplateError(UserError):
    pass


class DownloadTransientError(UserError):
    def __init__(self, message: str, *, retry_after: float = 0.0):
        super().__init__(message, transient=True)
        self.retry_after = retry_after


class DownloadPermanentError(UserError):
    def __init__(self, message: str):
        super().__init__(message, transient=False)


class PausedByUser(Exception):
    """Служебный сигнал: задача поставлена на паузу, .part сохраняется."""


class CancelledByUser(Exception):
    """Служебный сигнал: задача отменена пользователем."""


_HTTP_STATUS_RE = re.compile(r"\((\d{3})\)")


def _status_from_message(message: str) -> int | None:
    match = _HTTP_STATUS_RE.search(message)
    if match:
        try:
            return int(match.group(1))
        except ValueError:
            return None
    return None


def translate_api_error(exc: BaseException) -> UserError:
    """Переводит исключение библиотеки/сети в UserError."""
    if isinstance(exc, UserError):
        return exc
    if isinstance(exc, UnauthorizedError):
        return AuthExpiredError()
    if isinstance(exc, NotFoundError):
        return UnavailableError()
    if isinstance(exc, InvalidBitrateError):
        return UnavailableError("У трека нет доступного качества для скачивания.")
    if isinstance(exc, BadRequestError):
        msg = str(exc).lower()
        if "captcha" in msg:
            return AccessDeniedError("Яндекс запросил капчу. Попробуйте войти в браузере и повторить.")
        return UserError(f"Яндекс.Музыка не приняла запрос: {exc}")
    if isinstance(exc, SchemaMismatchError):
        return ApiChangedError()
    if isinstance(exc, (TimedOutError, asyncio.TimeoutError)):
        return NoNetworkError("Сервер Яндекс.Музыки не ответил вовремя. Попробуйте ещё раз.")
    if isinstance(exc, DeviceAuthError):
        return UserError(str(exc) or "Не удалось войти по коду.")
    if isinstance(exc, YmNetworkError):
        text = str(exc)
        status = _status_from_message(text)
        if status == 429:
            return RateLimitedError()
        if status in (401, 403):
            return AuthExpiredError()
        if status is not None and 500 <= status < 600:
            return NoNetworkError("Сервер Яндекс.Музыки временно недоступен. Попробуйте позже.")
        return NoNetworkError()
    if isinstance(exc, YandexMusicError):
        return UserError(str(exc) or "Ошибка Яндекс.Музыки.")
    if isinstance(exc, aiohttp.ClientResponseError):
        if exc.status == 401:
            return AuthExpiredError()
        if exc.status == 403:
            return DownloadTransientError("Ссылка на файл истекла. Повторяем загрузку.")
        if exc.status == 404:
            return UnavailableError()
        if exc.status == 429:
            return RateLimitedError(retry_after=float(exc.headers.get("Retry-After", 5) or 5))
        if 500 <= exc.status < 600:
            return DownloadTransientError(f"Сервер отдал ошибку {exc.status}. Повторяем.")
        return DownloadPermanentError(f"Сервер отдал ошибку {exc.status}.")
    if isinstance(exc, aiohttp.ClientError):
        return DownloadTransientError("Обрыв соединения при загрузке. Повторяем.")
    if isinstance(exc, OSError):
        if exc.errno == errno.ENOSPC:
            return NoSpaceError()
        return UserError(f"Ошибка файловой системы: {exc.strerror or exc}")
    return UserError("Не удалось выполнить операцию. Подробности записаны в лог.")


def describe_error(exc: BaseException) -> str:
    """Возвращает человекочитаемое сообщение, никогда не трейсбек."""
    return translate_api_error(exc).message


def is_transient(exc: BaseException) -> bool:
    return translate_api_error(exc).transient


def no_space_message(free_bytes: int, need_bytes: int) -> str:
    free_gib = free_bytes / (1024**3)
    need_gib = need_bytes / (1024**3)
    return (
        f"Недостаточно места на диске: свободно {free_gib:.1f} ГБ, "
        f"для загрузки нужно около {need_gib:.1f} ГБ."
    )


def raise_translated(exc: BaseException) -> NoReturn:
    raise translate_api_error(exc) from exc
