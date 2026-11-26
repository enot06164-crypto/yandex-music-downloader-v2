"""Общий контекст приложения: настройки, кэш, API, загрузчик, очередь."""

from __future__ import annotations

import logging
from typing import Callable

from . import paths
from .auth import AuthService, TokenData, TokenStore
from .cache import Cache
from .config import Config
from .covers import CoverStore
from .downloader import Downloader
from .errors import UserError
from .models import AccountInfo
from .queue import QueueManager
from .ym_api import YandexAPI

log = logging.getLogger(__name__)

Notifier = Callable[[str, str], None]


class AppContext:
    """Всё, что нужно страницам интерфейса, в одном объекте."""

    def __init__(self, config: Config):
        paths.ensure_dirs()
        self.config = config
        self.cache = Cache(paths.DB_FILE, config.cache_max_bytes)
        self.cover_store = CoverStore(paths.COVER_DIR)
        self.token_store = TokenStore(paths.TOKEN_FILE)
        self.auth = AuthService()
        self.token: TokenData | None = None
        self.api: YandexAPI | None = None
        self.account = AccountInfo()
        self.notifier: Notifier | None = None
        self.auth_lost_handler: Callable[[], None] | None = None
        self.auth_changed_handler: Callable[[], None] | None = None

        self.downloader = Downloader(lambda: self.api, config, self.cache, self.cover_store)
        self.queue = QueueManager(self.downloader, config, self.cache)

    # ------------------------------------------------------------------ notifications
    def set_notifier(self, notifier: Notifier | None) -> None:
        self.notifier = notifier

    def notify(self, text: str, level: str = "info") -> None:
        log.info("Уведомление [%s]: %s", level, text)
        if self.notifier is not None:
            try:
                self.notifier(text, level)
            except Exception:
                log.exception("Не удалось показать уведомление")

    # ------------------------------------------------------------------ auth
    @property
    def is_authenticated(self) -> bool:
        return self.api is not None and bool(self.token and self.token.access_token)

    def set_auth_lost_handler(self, handler: Callable[[], None] | None) -> None:
        self.auth_lost_handler = handler

    def set_auth_changed_handler(self, handler: Callable[[], None] | None) -> None:
        self.auth_changed_handler = handler

    def _on_auth_lost(self) -> None:
        self.clear_token()
        self.notify("Сессия истекла. Войдите в Яндекс.Музыку заново.", "error")
        if self.auth_lost_handler is not None:
            try:
                self.auth_lost_handler()
            except Exception:
                log.exception("Ошибка обработчика потери сессии")

    def _make_api(self, token: TokenData) -> YandexAPI:
        return YandexAPI(
            token.access_token,
            self.config,
            self.cache,
            # dataclass всегда truthy, поэтому `self.account or …` никогда
            # не доходил до запасного значения из токена.
            account=self.account if self.account is not None else token.account_info,
            on_auth_lost=self._on_auth_lost,
        )

    async def apply_token(self, token: TokenData) -> AccountInfo:
        """Проверяет токен, сохраняет его и включает авторизованный API."""
        account = await self.auth.fetch_account(token.access_token)
        token.with_account(account)
        self.token_store.save(token)
        self.token = token
        self.account = account
        self.api = self._make_api(token)
        self.api.account = account
        self.notify(
            f"Вход выполнен: {account.pretty_name}" + ("" if account.has_plus else " (без Плюса)"),
            "success",
        )
        if not account.has_plus:
            self.notify(
                "Без Яндекс Плюса доступны только 30-секундные превью, FLAC недоступен.",
                "warning",
            )
        if self.auth_changed_handler is not None:
            try:
                self.auth_changed_handler()
            except Exception:
                log.exception("Ошибка обработчика смены аккаунта")
        return account

    def preload_token(self) -> TokenData | None:
        """Быстро подхватывает сохранённый токен без обращения к сети."""
        token = self.token_store.load()
        if token is None:
            return None
        if token.is_expired():
            log.info("Сохранённый токен истёк по времени — удаляю")
            self.token_store.clear()
            return None
        self.token = token
        self.account = token.account_info
        self.api = self._make_api(token)
        return token

    async def validate_saved_token(self) -> AccountInfo | None:
        """Фоновая проверка токена при старте. Не бросает исключений."""
        token = self.token_store.load()
        if token is None:
            return None
        if token.is_expired():
            log.info("Сохранённый токен истёк по времени — удаляю")
            self.clear_token()
            return None
        self.token = token
        self.account = token.account_info
        # Даём интерфейсу сразу данные из кэша, даже если сети нет.
        self.api = self._make_api(token)
        try:
            account = await self.auth.fetch_account(token.access_token)
        except UserError as exc:
            log.warning("Проверка сохранённого токена не удалась: %s", exc.message)
            if "истек" in exc.message.casefold() or "войдите" in exc.message.casefold():
                self.clear_token()
                return None
            # Сеть недоступна — работаем с сохранённым аккаунтом.
            return self.account if self.account.uid else None
        except Exception as exc:
            log.warning("Проверка токена: %s", exc)
            return self.account if self.account.uid else None
        token.with_account(account)
        try:
            self.token_store.save(token)
        except OSError:
            pass
        self.account = account
        self.api = self._make_api(token)
        self.api.account = account
        return account

    async def login_deviceless(self, token: TokenData) -> AccountInfo:
        return await self.apply_token(token)

    def clear_token(self) -> None:
        self.token_store.clear()
        self.token = None
        self.api = None
        self.account = AccountInfo()

    def logout(self) -> None:
        self.queue.cancel_all()
        self.clear_token()
        self.notify("Вы вышли из аккаунта.", "info")
        if self.auth_changed_handler is not None:
            try:
                self.auth_changed_handler()
            except Exception:
                log.exception("Ошибка обработчика выхода")

    async def refresh_account(self) -> AccountInfo:
        if self.api is None:
            raise UserError("Нужно войти в аккаунт Яндекс.Музыки.")
        account = await self.api.refresh_account()
        self.account = account
        if self.token is not None:
            self.token.with_account(account)
            try:
                self.token_store.save(self.token)
            except OSError:
                pass
        if self.auth_changed_handler is not None:
            try:
                self.auth_changed_handler()
            except Exception:
                pass
        return account

    # ------------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        self.queue.start()

    async def shutdown(self) -> None:
        try:
            await self.queue.stop()
        except Exception:
            log.exception("Ошибка остановки очереди")
        try:
            await self.downloader.close()
        except Exception:
            log.exception("Ошибка закрытия HTTP-сессии")
        if self.api is not None:
            try:
                await self.api.close()
            except Exception:
                pass
        try:
            self.cache.close()
        except Exception:
            log.exception("Ошибка закрытия базы")
