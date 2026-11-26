"""Диалог входа: ссылка implicit flow и код устройства (device flow)."""

from __future__ import annotations

import asyncio
import logging

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..auth import TokenData, TokenParseError, build_oauth_url, open_external, parse_token_input
from ..errors import UserError, translate_api_error
from . import theme
from .icons import logo_pixmap
from .widgets import hline, make_button

log = logging.getLogger(__name__)


class AuthDialog(QDialog):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle("Вход в Яндекс.Музыку")
        self.setModal(True)
        self.setFixedWidth(620)
        self._task: asyncio.Task | None = None
        self._device_cancelled = False
        self._device_active = False
        self.token: TokenData | None = None
        self._build_ui()

    # ------------------------------------------------------------------ ui
    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(30, 24, 30, 20)
        root.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(14)
        logo = QLabel(self)
        logo.setPixmap(logo_pixmap(52, theme.current_colors()["name"], 0))
        header.addWidget(logo, 0, Qt.AlignmentFlag.AlignTop)
        text_box = QVBoxLayout()
        text_box.setSpacing(2)
        eyebrow = QLabel("ВХОД  /  ЛИЧНЫЙ АРХИВ", self)
        eyebrow.setObjectName("WelcomeEyebrow")
        text_box.addWidget(eyebrow)
        title = QLabel("Вход в архив", self)
        title.setObjectName("PageTitle")
        text_box.addWidget(title)
        subtitle = QLabel(
            "Пароль вводится только на сайте Яндекса. Приложение сохраняет токен "
            "локально с правами доступа 600.",
            self,
        )
        subtitle.setObjectName("Muted")
        subtitle.setWordWrap(True)
        text_box.addWidget(subtitle)
        header.addLayout(text_box, 1)
        root.addLayout(header)
        root.addWidget(hline(self))

        self.tabs = QTabWidget(self)
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self._build_link_tab(), "Ссылка из браузера")
        self.tabs.addTab(self._build_device_tab(), "Войти по коду")
        root.addWidget(self.tabs)

        self.status_label = QLabel("", self)
        self.status_label.setWordWrap(True)
        self.status_label.hide()
        root.addWidget(self.status_label)
        self.progress = QProgressBar(self)
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        root.addWidget(self.progress)

        footer = QHBoxLayout()
        footer.setSpacing(8)
        self.skip_button = make_button("Продолжить без входа", flat=True, parent=self)
        self.skip_button.clicked.connect(self.reject)
        footer.addWidget(self.skip_button)
        footer.addStretch(1)
        self.cancel_button = make_button("Отмена", flat=True, parent=self)
        self.cancel_button.clicked.connect(self._cancel_and_close)
        footer.addWidget(self.cancel_button)
        root.addLayout(footer)

    def _build_link_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(2, 16, 2, 6)
        layout.setSpacing(11)

        steps = (
            ("01", "Нажмите «Открыть браузер» и войдите в свой аккаунт Яндекса."),
            ("02", "После входа скопируйте адрес страницы целиком — в нём есть фрагмент #access_token=…"),
            ("03", "Вставьте скопированную ссылку ниже и нажмите «Войти»."),
        )
        for number, text in steps:
            row = QHBoxLayout()
            row.setSpacing(12)
            index = QLabel(number, tab)
            index.setObjectName("StatusIndex")
            index.setAlignment(Qt.AlignmentFlag.AlignTop)
            row.addWidget(index)
            label = QLabel(text, tab)
            label.setObjectName("Muted")
            label.setWordWrap(True)
            row.addWidget(label, 1)
            layout.addLayout(row)

        layout.addSpacing(4)
        open_row = QHBoxLayout()
        open_button = make_button("Открыть браузер", "external", accent=True, parent=tab)
        open_button.clicked.connect(self._open_browser)
        open_row.addWidget(open_button)
        self.oauth_url_label = QLabel("oauth.yandex.ru/authorize", tab)
        self.oauth_url_label.setObjectName("Faint")
        self.oauth_url_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.oauth_url_label.setToolTip(build_oauth_url())
        open_row.addWidget(self.oauth_url_label, 1)
        layout.addLayout(open_row)

        self.link_field = QLineEdit(tab)
        self.link_field.setPlaceholderText("https://music.yandex.ru/#access_token=…")
        self.link_field.setMinimumHeight(40)
        self.link_field.setAccessibleName("Ссылка или токен Яндекс.Музыки")
        self.link_field.returnPressed.connect(self._login_link)
        self.link_field.textChanged.connect(lambda _: self._clear_error())
        layout.addWidget(self.link_field)

        row = QHBoxLayout()
        paste_button = make_button("Вставить из буфера", "copy", parent=tab)
        paste_button.clicked.connect(self._paste)
        row.addWidget(paste_button)
        row.addStretch(1)
        self.login_button = make_button("Войти", "check", accent=True, parent=tab)
        self.login_button.setMinimumWidth(120)
        self.login_button.setAccessibleName("Войти по ссылке")
        self.login_button.clicked.connect(self._login_link)
        row.addWidget(self.login_button)
        layout.addLayout(row)
        layout.addStretch(1)
        return tab

    def _build_device_tab(self) -> QWidget:
        tab = QWidget(self)
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(2, 16, 2, 6)
        layout.setSpacing(11)
        instructions = QLabel(
            "Если браузер не открывается или неудобно копировать ссылку, "
            "получите код и введите его на странице Яндекса. Код действует ограниченное время.",
            tab,
        )
        instructions.setWordWrap(True)
        layout.addWidget(instructions)

        self.device_button = make_button("Получить код", "link", accent=True, parent=tab)
        self.device_button.setAccessibleName("Получить код для входа")
        self.device_button.clicked.connect(self._start_device)
        layout.addWidget(self.device_button, 0, Qt.AlignmentFlag.AlignLeft)

        self.code_label = QLabel("", tab)
        self.code_label.setObjectName("DeviceCode")
        self.code_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.code_label.hide()
        layout.addWidget(self.code_label)

        self.device_info = QLabel("", tab)
        self.device_info.setObjectName("Muted")
        self.device_info.setWordWrap(True)
        self.device_info.hide()
        layout.addWidget(self.device_info)

        self.device_open_button = make_button("Открыть страницу подтверждения", "external", parent=tab)
        self.device_open_button.clicked.connect(self._open_device_page)
        self.device_open_button.hide()
        layout.addWidget(self.device_open_button, 0, Qt.AlignmentFlag.AlignLeft)
        self._verification_url = ""
        layout.addStretch(1)
        return tab

    # ------------------------------------------------------------------ helpers
    def _set_busy(self, busy: bool, text: str = "") -> None:
        self.progress.setVisible(busy)
        self.login_button.setEnabled(not busy)
        self.device_button.setEnabled(not busy)
        self.link_field.setEnabled(not busy)
        self.tabs.tabBar().setEnabled(not busy)
        if busy and text:
            self._show_status(text, "info")

    def _show_status(self, text: str, level: str = "error") -> None:
        c = theme.current_colors()
        color = {
            "error": c["danger"],
            "warning": c["warning"],
            "success": c["success"],
            "info": c["muted"],
        }.get(level, c["muted"])
        self.status_label.setStyleSheet(f"color: {color};")
        self.status_label.setText(text)
        self.status_label.show()

    def _show_error(self, text: str) -> None:
        self._set_busy(False)
        self._show_status(text, "error")

    def _clear_error(self) -> None:
        self.status_label.hide()

    def _paste(self) -> None:
        text = QGuiApplication.clipboard().text().strip()
        if text:
            self.link_field.setText(text)
        else:
            self._show_status("Буфер обмена пуст.", "warning")

    def _open_browser(self) -> None:
        if not open_external(build_oauth_url()):
            self._show_status(
                "Не удалось открыть браузер. Скопируйте адрес вручную и откройте его.",
                "warning",
            )

    def _open_device_page(self) -> None:
        if self._verification_url and not open_external(self._verification_url):
            self._show_status("Не удалось открыть браузер. Откройте адрес вручную.", "warning")

    # ------------------------------------------------------------------ implicit flow
    def _login_link(self) -> None:
        raw = self.link_field.text().strip()
        if not raw:
            self._show_status("Вставьте ссылку из браузера или токен.", "warning")
            self.link_field.setFocus()
            return
        try:
            token = parse_token_input(raw)
        except TokenParseError as exc:
            self._show_error(str(exc))
            return
        self._set_busy(True, "Проверяю токен…")
        self._run(self._finish_login(token))

    def _run(self, coro) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = asyncio.ensure_future(coro)
        self._task.add_done_callback(self._on_task_done)

    def _on_task_done(self, task: asyncio.Task) -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            log.exception("Ошибка входа", exc_info=exc)
            self._show_error(translate_api_error(exc).message)

    async def _finish_login(self, token: TokenData) -> None:
        try:
            await self.ctx.apply_token(token)
        except UserError as exc:
            self._show_error(exc.message)
            return
        except Exception as exc:
            self._show_error(translate_api_error(exc).message)
            return
        self.token = token
        await asyncio.sleep(0)
        self.accept()

    # ------------------------------------------------------------------ device flow
    def _start_device(self) -> None:
        self._device_cancelled = False
        self._device_active = True
        self.task_placeholder = None
        self._set_busy(True, "Запрашиваю код у Яндекса…")
        self.code_label.hide()
        self.device_info.hide()
        self.device_open_button.hide()
        self._run(self._device_flow())

    async def _device_flow(self) -> None:
        try:
            token = await self.ctx.auth.device_login(
                self._on_device_code,
                lambda: self._device_cancelled or not self.isVisible(),
            )
        except asyncio.CancelledError:
            raise
        except UserError as exc:
            self._device_active = False
            self._show_error(exc.message)
            return
        except Exception as exc:
            self._device_active = False
            self._show_error(translate_api_error(exc).message)
            return
        self._device_active = False
        if self._device_cancelled:
            return
        self._set_busy(True, "Код подтверждён, завершаю вход…")
        await self._finish_login(token)

    def _on_device_code(self, code) -> None:
        if not self.isVisible():
            return
        self._set_busy(True)
        self.code_label.setText(code.user_code)
        self.code_label.show()
        self._verification_url = code.verification_url
        minutes = max(1, int((code.expires_in or 300) // 60))
        self.device_info.setText(
            f"Введите код на странице {code.verification_url}. "
            f"Код действует около {minutes} мин. Ожидаю подтверждения…"
        )
        self.device_info.show()
        self.device_open_button.show()
        self.code_label.setToolTip(code.user_code)
        QGuiApplication.clipboard().setText(code.user_code)
        self._show_status("Код скопирован в буфер обмена.", "info")

    def _cancel_device(self) -> None:
        self._device_cancelled = True
        self._device_active = False
        if self._task is not None:
            self._task.cancel()
        self._set_busy(False)
        self.code_label.hide()
        self.device_info.hide()
        self.device_open_button.hide()
        self._show_status("Вход по коду отменён.", "info")

    def _cancel_and_close(self) -> None:
        self._device_cancelled = True
        self.reject()

    # ------------------------------------------------------------------ close
    def reject(self) -> None:
        self._device_cancelled = True
        if self._task is not None and not self._task.done():
            self._task.cancel()
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._device_cancelled = True
        if self._task is not None and not self._task.done():
            self._task.cancel()
        super().closeEvent(event)
