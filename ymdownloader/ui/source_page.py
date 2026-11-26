"""Страница источника: загрузка, ошибки, CollectionView."""

from __future__ import annotations

import asyncio
import logging

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import QLabel, QProgressBar, QStackedWidget, QVBoxLayout, QWidget

from ..errors import AuthExpiredError, UserError
from ..models import SourceResult
from ..sources import Source
from .collection import CollectionView
from .covers import CoverProvider
from .widgets import EmptyState, make_button

log = logging.getLogger(__name__)


class SourcePage(QWidget):
    openItem = Signal(object)
    infoRequested = Signal(object)
    trackSelected = Signal(object)
    loaded = Signal(str)
    authRequired = Signal()

    def __init__(self, ctx, covers: CoverProvider, source: Source, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.covers = covers
        self.source = source
        self.collection: CollectionView | None = None
        self._task: asyncio.Task | None = None
        self._disposed = False
        self._started = False

        self.root_layout = QVBoxLayout(self)
        self.root_layout.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget(self)
        self.root_layout.addWidget(self.stack, 1)

        self.loading = QWidget(self.stack)
        loading_layout = QVBoxLayout(self.loading)
        loading_layout.setContentsMargins(48, 64, 48, 24)
        loading_layout.setSpacing(10)
        loading_layout.addStretch(1)
        loading_kicker = QLabel("ЧИТАЮ КАТАЛОГ", self.loading)
        loading_kicker.setObjectName("WelcomeEyebrow")
        loading_kicker.setAlignment(Qt.AlignmentFlag.AlignCenter)
        loading_layout.addWidget(loading_kicker)
        loading_icon = QLabel("33⅓", self.loading)
        loading_icon.setObjectName("PageTitle")
        loading_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        loading_layout.addWidget(loading_icon)
        self.loading_label = QLabel("Загружаю данные из Яндекс.Музыки…", self.loading)
        self.loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.loading_label.setObjectName("Muted")
        loading_layout.addWidget(self.loading_label)
        bar = QProgressBar(self.loading)
        bar.setRange(0, 0)
        bar.setTextVisible(False)
        bar.setFixedHeight(3)
        bar.setMaximumWidth(260)
        loading_layout.addWidget(bar, 0, Qt.AlignmentFlag.AlignHCenter)
        loading_layout.addStretch(1)
        self.stack.addWidget(self.loading)

        self.error_state = EmptyState(
            "Не удалось загрузить",
            "Проверьте подключение к интернету и попробуйте ещё раз.",
            "cancel",
            self.stack,
        )
        retry = make_button("Повторить", "retry", accent=True, parent=self.error_state)
        retry.clicked.connect(self.reload)
        self.error_state.add_button(retry)
        self.stack.addWidget(self.error_state)
        self.stack.setCurrentWidget(self.loading)

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._started:
            return
        self._started = True
        QTimer.singleShot(0, self._launch)

    def _launch(self) -> None:
        if self._disposed:
            return
        self._task = asyncio.ensure_future(self._load())

    def reload(self) -> None:
        if self._disposed:
            return
        if self._task is not None:
            self._task.cancel()
        self.stack.setCurrentWidget(self.loading)
        self.loading_label.setText("Обновляю данные…")
        self._task = asyncio.ensure_future(self._load())

    async def _load(self) -> None:
        try:
            result = await self.source.load()
        except asyncio.CancelledError:
            raise
        except AuthExpiredError as exc:
            if self._disposed:
                return
            self.error_state.set_text("Нужно войти в аккаунт", exc.message)
            self.stack.setCurrentWidget(self.error_state)
            self.authRequired.emit()
            return
        except UserError as exc:
            if self._disposed:
                return
            self.error_state.set_text("Не удалось загрузить", exc.message)
            self.stack.setCurrentWidget(self.error_state)
            return
        except Exception as exc:
            log.exception("Ошибка загрузки источника")
            if self._disposed:
                return
            self.error_state.set_text(
                "Не удалось загрузить",
                "Произошла непредвиденная ошибка. Подробности записаны в лог приложения.",
            )
            self.stack.setCurrentWidget(self.error_state)
            return
        if self._disposed:
            return
        try:
            self._show_result(result)
        except Exception:
            # Исключение при построении интерфейса результата иначе гасилось
            # обработчиком цикла событий — страница навсегда оставалась
            # в состоянии «Загружаю…» без кнопки «Повторить».
            log.exception("Не удалось показать результат источника")
            self.error_state.set_text(
                "Не удалось показать данные",
                "Источник вернул данные, но при построении страницы произошла ошибка. "
                "Подробности записаны в лог приложения.",
            )
            self.stack.setCurrentWidget(self.error_state)

    def _show_result(self, result: SourceResult) -> None:
        if self.collection is None:
            self.collection = CollectionView(self.ctx, self.covers, self)
            self.collection.openItem.connect(self.openItem)
            self.collection.infoRequested.connect(self.infoRequested)
            self.collection.trackSelected.connect(self.trackSelected)
            self.stack.addWidget(self.collection)
        self.collection.set_result(result)
        self.stack.setCurrentWidget(self.collection)
        self.loaded.emit(result.title)

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        if self._task is not None:
            self._task.cancel()
            self._task = None
        if self.collection is not None:
            self.collection.dispose()
            self.collection = None
