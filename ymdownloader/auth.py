"""Авторизация Яндекс.Музыки: implicit flow, разбор ссылки, device flow, токен."""

from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import time
import webbrowser
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, unquote, urlparse

from yandex_music import ClientAsync
from yandex_music.exceptions import UnauthorizedError

from . import paths
from .models import AccountInfo

log = logging.getLogger(__name__)

OAUTH_CLIENT_ID = "23cabbbdc6cd418abb4b39c32c41195d"
OAUTH_AUTHORIZE_URL = "https://oauth.yandex.ru/authorize"
OAUTH_DEVICE_URL = "https://oauth.yandex.ru/device"


class TokenParseError(ValueError):
    """Ссылка/токен не распознаны."""


@dataclass(slots=True)
class TokenData:
    access_token: str
    token_type: str = "bearer"
    expires_in: int = 0
    obtained_at: float = field(default_factory=time.time)
    refresh_token: str | None = None
    account: dict[str, Any] = field(default_factory=dict)

    @property
    def expires_at(self) -> float:
        if self.expires_in and self.expires_in > 0:
            return self.obtained_at + self.expires_in
        return 0.0

    def is_expired(self, margin: int = 60) -> bool:
        if not self.expires_at:
            return False
        return time.time() >= self.expires_at - margin

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TokenData":
        token = str(data.get("access_token") or "").strip()
        if not token:
            raise ValueError("empty access_token")
        account = data.get("account") or {}
        return cls(
            access_token=token,
            token_type=str(data.get("token_type") or "bearer"),
            expires_in=int(data.get("expires_in") or 0),
            obtained_at=float(data.get("obtained_at") or time.time()),
            refresh_token=data.get("refresh_token") or None,
            account=account if isinstance(account, dict) else {},
        )

    @property
    def account_info(self) -> AccountInfo:
        return AccountInfo.from_dict(self.account)

    def with_account(self, account: AccountInfo) -> "TokenData":
        self.account = account.to_dict()
        return self


class TokenStore:
    def __init__(self, path: Path | None = None):
        self.path = path or paths.TOKEN_FILE

    def load(self) -> TokenData | None:
        if not self.path.exists():
            return None
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            token = TokenData.from_dict(raw)
            try:
                self.path.chmod(paths.TOKEN_FILE_MODE)
            except OSError:
                pass
            return token
        except (OSError, ValueError, TypeError) as exc:
            log.warning("Файл токена не прочитан (%s), удаляю", exc)
            self.clear()
            return None

    def save(self, token: TokenData) -> None:
        payload = json.dumps(token.to_dict(), ensure_ascii=False, indent=2)
        paths.atomic_write_text(self.path, payload + "\n", mode=paths.TOKEN_FILE_MODE)

    def clear(self) -> None:
        try:
            self.path.unlink(missing_ok=True)
        except OSError as exc:
            log.warning("Не удалось удалить файл токена: %s", exc)


def build_oauth_url() -> str:
    return f"{OAUTH_AUTHORIZE_URL}?response_type=token&client_id={OAUTH_CLIENT_ID}"


def parse_token_input(text: str) -> TokenData:
    """Достаёт access_token из вставленной ссылки, JSON или голого токена."""
    raw = (text or "").strip().strip('"').strip("'")
    if not raw:
        raise TokenParseError("Вставьте ссылку из адресной строки или сам токен.")

    # JSON на случай копирования ответа OAuth
    if raw.startswith("{"):
        try:
            data = json.loads(raw)
            if isinstance(data, dict) and data.get("access_token"):
                return _token_from_fields(data)
        except ValueError:
            pass

    lowered = raw.lower()
    has_token_marker = "access_token=" in lowered or "#access_token" in lowered or "token=" in lowered
    looks_like_url = "://" in raw or raw.startswith("music.yandex") or raw.startswith("oauth.yandex")

    if has_token_marker or looks_like_url:
        parsed = urlparse(raw if "://" in raw else "https://" + raw)
        params: dict[str, list[str]] = {}
        for chunk in (parsed.fragment, parsed.query):
            if chunk:
                for key, values in parse_qs(chunk, keep_blank_values=False).items():
                    params.setdefault(key, []).extend(values)
        if not params and "=" in raw:
            for key, values in parse_qs(raw.lstrip("?#"), keep_blank_values=False).items():
                params.setdefault(key, []).extend(values)

        error = _first(params, "error")
        if error:
            description = _first(params, "error_description") or error
            raise TokenParseError(f"Яндекс вернул ошибку входа: {unquote(description)}")
        token = _first(params, "access_token") or _first(params, "token")
        if token:
            return _token_from_fields(
                {
                    "access_token": token,
                    "token_type": _first(params, "token_type") or "bearer",
                    "expires_in": _first(params, "expires_in") or 0,
                    "refresh_token": _first(params, "refresh_token") or None,
                }
            )
        raise TokenParseError(
            "В ссылке нет access_token. Скопируйте адрес целиком после входа — "
            "в нём должен быть фрагмент #access_token=…"
        )

    # Голый токен
    if len(raw) >= 20 and " " not in raw and "\n" not in raw:
        return TokenData(access_token=raw)
    raise TokenParseError("Не похоже на токен или ссылку. Скопируйте её целиком из адресной строки браузера.")


def _first(params: dict[str, list[str]], key: str) -> str | None:
    values = params.get(key)
    if not values:
        return None
    value = values[0]
    return unquote(value) if isinstance(value, str) else value


def _token_from_fields(data: dict[str, Any]) -> TokenData:
    token = str(data.get("access_token") or "").strip()
    if not token:
        raise TokenParseError("Пустой access_token.")
    try:
        expires_in = int(data.get("expires_in") or 0)
    except (TypeError, ValueError):
        expires_in = 0
    return TokenData(
        access_token=token,
        token_type=str(data.get("token_type") or "bearer"),
        expires_in=expires_in,
        obtained_at=time.time(),
        refresh_token=data.get("refresh_token") or None,
    )


def open_external(url: str) -> bool:
    """Открывает URL в системном браузере (xdg-open, затем webbrowser)."""
    try:
        subprocess.Popen(
            ["xdg-open", url],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        return True
    except (OSError, ValueError):
        pass
    try:
        return bool(webbrowser.open(url))
    except Exception:
        return False


class AuthService:
    """Сетевые операции авторизации. Вызывающий сам решает, где их запускать."""

    @staticmethod
    async def fetch_account(token: str, timeout: float = 25.0) -> AccountInfo:
        client = ClientAsync(token=token)
        status = await asyncio.wait_for(client.account_status(), timeout=timeout)
        if status is None:
            raise UnauthorizedError("Пустой статус аккаунта")
        return AccountInfo.from_status(status)

    @staticmethod
    async def fetch_account_with_client(token: str, timeout: float = 25.0) -> tuple[AccountInfo, ClientAsync]:
        client = ClientAsync(token=token)
        status = await asyncio.wait_for(client.account_status(), timeout=timeout)
        if status is None:
            raise UnauthorizedError("Пустой статус аккаунта")
        return AccountInfo.from_status(status), client

    @staticmethod
    async def device_login(
        on_code: Callable[[Any], Awaitable[None] | None],
        should_cancel: Callable[[], bool],
        timeout: float | None = None,
    ) -> TokenData:
        client = ClientAsync()
        oauth = await client.device_auth(
            on_code=on_code,
            should_cancel=should_cancel,
            device_name="YM Downloader",
            timeout=timeout,
        )
        return TokenData(
            access_token=oauth.access_token,
            token_type=oauth.token_type or "bearer",
            expires_in=int(oauth.expires_in or 0),
            obtained_at=time.time(),
            refresh_token=oauth.refresh_token,
        )


def validate_token_sync(token: str, timeout: float = 25.0) -> tuple[AccountInfo, None]:
    """Синхронная проверка токена для запуска в отдельном потоке (QThread)."""

    async def _run() -> AccountInfo:
        return await AuthService.fetch_account(token, timeout=timeout)

    return asyncio.run(_run()), None


__all__ = [
    "AuthService",
    "TokenData",
    "TokenParseError",
    "TokenStore",
    "build_oauth_url",
    "open_external",
    "parse_token_input",
    "validate_token_sync",
]
