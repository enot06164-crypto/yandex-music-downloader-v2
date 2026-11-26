"""Страница поиска: подсказки, недавние запросы, результаты по разделам."""

from __future__ import annotations

import asyncio
import logging

from PySide6.QtCore import QTimer, Qt, Signal, QStringListModel
from PySide6.QtWidgets import (
    QCompleter,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..errors import AuthExpiredError, UserError
from ..sources import SearchSource
from . import theme
from .collection import CollectionView
from .covers import CoverProvider
from .icons import icon
from .widgets import EmptyState, hline, make_button

log = logging.getLogger(__name__)


class SearchPage(QWidget):
    openItem = Signal(object)
    infoRequested = Signal(object)
    trackSelected = Signal(object)
    authRequired = Signal()

    def __init__(self, ctx, covers: CoverProvider, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.covers = covers
        self.collection: CollectionView | None = None
        self._search_task: asyncio.Task | None = None
        self._suggest_task: asyncio.Task | None = None
        self._disposed = False
        self._last_query = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        top = QWidget(self)
        top_layout = QVBoxLayout(top)
        top_layout.setContentsMargins(40, 26, 40, 16)
        top_layout.setSpacing(4)
        eyebrow = QLabel("07  /  ПОИСК", top)
        eyebrow.setObjectName("WelcomeEyebrow")
        top_layout.addWidget(eyebrow)
        title = QLabel("Найти в архиве", top)
        title.setObjectName("PageTitle")
        top_layout.addWidget(title)
        subtitle = QLabel("Треки, альбомы, артисты, плейлисты, подкасты", top)
        subtitle.setObjectName("PageSubtitle")
        top_layout.addWidget(subtitle)
        top_layout.addSpacing(10)

        search_row = QHBoxLayout()
        search_row.setSpacing(0)
        self.field = QLineEdit(top)
        self.field.setObjectName("SearchField")
        self.field.setPlaceholderText("Введите название, исполнителя или ссылку…")
        self.field.setClearButtonEnabled(True)
        self.field.setMinimumHeight(46)
        self.field.setAccessibleName("Поисковый запрос")
        self.field.addAction(icon("search", theme.current_colors()["muted"], 16), QLineEdit.ActionPosition.LeadingPosition)
        self.field.returnPressed.connect(self.search)
        self.field.textEdited.connect(self._on_text_edited)
        self.field.textChanged.connect(self._on_text_changed)
        search_row.addWidget(self.field, 1)
        self.search_button = make_button("Найти", "search", accent=True, parent=top)
        self.search_button.setMinimumHeight(46)
        self.search_button.setAccessibleName("Найти")
        self.search_button.clicked.connect(self.search)
        search_row.addWidget(self.search_button)
        top_layout.addLayout(search_row)

        self.completer_model = QStringListModel(self)
        self.completer = QCompleter(self.completer_model, self)
        self.completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.completer.setMaxVisibleItems(8)
        self.completer.activated.connect(self._on_suggestion)
        self.field.setCompleter(self.completer)
        root.addWidget(top)
        root.addWidget(hline(self))

        self.stack = QStackedWidget(self)
        root.addWidget(self.stack, 1)

        self.welcome = QWidget(self.stack)
        welcome_layout = QVBoxLayout(self.welcome)
        welcome_layout.setContentsMargins(40, 0, 40, 24)
        welcome_layout.setSpacing(8)
        self.search_hero = EmptyState(
            "Найдите свою музыку",
            "Введите название трека, альбома или исполнителя. "
            "Результаты можно отмечать галочками и скачивать целиком.",
            "search",
            self.welcome,
            kicker="ПОИСК / 00",
        )
        welcome_layout.addWidget(self.search_hero, 1)
        self.recent_title = QLabel("НЕДАВНИЕ ЗАПРОСЫ", self.welcome)
        self.recent_title.setObjectName("SectionTitle")
        welcome_layout.addWidget(self.recent_title)
        self.recent_widget = QWidget(self.welcome)
        self.recent_layout = QGridLayout(self.recent_widget)
        self.recent_layout.setContentsMargins(0, 0, 0, 0)
        self.recent_layout.setHorizontalSpacing(10)
        self.recent_layout.setVerticalSpacing(0)
        welcome_layout.addWidget(self.recent_widget)
        self.clear_recent = make_button("Очистить историю поиска", flat=True, parent=self.welcome)
        self.clear_recent.clicked.connect(self._clear_recent)
        welcome_layout.addWidget(self.clear_recent, 0, Qt.AlignmentFlag.AlignLeft)
        welcome_layout.addStretch(1)
        self.stack.addWidget(self.welcome)

        self.loading = QWidget(self.stack)
        loading_layout = QVBoxLayout(self.loading)
        loading_layout.setContentsMargins(24, 70, 24, 24)
        loading_layout.addStretch(1)
        self.loading_label = QLabel("Ищу в Яндекс.Музыке…", self.loading)
        self.loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.loading_label.setObjectName("Muted")
        loading_layout.addWidget(self.loading_label)
        bar = QProgressBar(self.loading)
        bar.setRange(0, 0)
        bar.setTextVisible(False)
        bar.setFixedHeight(4)
        bar.setMaximumWidth(260)
        loading_layout.addWidget(bar, 0, Qt.AlignmentFlag.AlignHCenter)
        loading_layout.addStretch(1)
        self.stack.addWidget(self.loading)

        self.error_state = EmptyState(
            "Поиск не удался",
            "Проверьте подключение к интернету и попробуйте ещё раз.",
            "cancel",
            self.stack,
        )
        retry = make_button("Повторить", "retry", accent=True, parent=self.error_state)
        retry.clicked.connect(lambda: self._run_search(self._last_query))
        self.error_state.add_button(retry)
        self.stack.addWidget(self.error_state)

        self._rebuild_recent()
        self.stack.setCurrentWidget(self.welcome)
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(320)
        self._debounce.timeout.connect(self._request_suggestions)

    # ------------------------------------------------------------------ public
    def focus_search(self) -> None:
        self.field.setFocus()
        self.field.selectAll()

    def search(self) -> None:
        query = self.field.text().strip()
        if not query:
            self.ctx.notify("Введите поисковый запрос.", "warning")
            self.field.setFocus()
            return
        self.ctx.config.add_recent_search(query)
        self._rebuild_recent()
        self._run_search(query)

    def dispose(self) -> None:
        self._disposed = True
        for task in (self._search_task, self._suggest_task):
            if task is not None:
                task.cancel()
        if self.collection is not None:
            self.collection.dispose()
            self.collection = None

    # ------------------------------------------------------------------ recent
    def _rebuild_recent(self) -> None:
        while self.recent_layout.count():
            item = self.recent_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        recent = self.ctx.config.recent_searches
        for index, query in enumerate(recent):
            button = make_button(
                f"{index + 1:02d}   {query}", "search", flat=True, parent=self.recent_widget
            )
            button.setToolTip(query)
            button.setAccessibleName(f"Недавний запрос: {query}")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setMinimumHeight(30)
            button.setStyleSheet("text-align: left;")
            button.clicked.connect(lambda _=False, q=query: self._search_recent(q))
            self.recent_layout.addWidget(button, index // 2, index % 2)
        self.recent_title.setVisible(bool(recent))
        self.recent_widget.setVisible(bool(recent))
        self.clear_recent.setVisible(bool(recent))

    def _search_recent(self, query: str) -> None:
        self.field.setText(query)
        self.search()

    def _clear_recent(self) -> None:
        self.ctx.config.recent_searches = []
        self.ctx.config.save()
        self._rebuild_recent()

    # ------------------------------------------------------------------ suggestions
    def _on_text_changed(self, text: str) -> None:
        if not text.strip():
            self._debounce.stop()
            self.completer_model.setStringList([])
            if self._search_task is None or self._search_task.done():
                self.stack.setCurrentWidget(self.welcome)

    def _on_text_edited(self, text: str) -> None:
        text = text.strip()
        if len(text) < 2:
            self._debounce.stop()
            return
        self._debounce.start()

    def _request_suggestions(self) -> None:
        text = self.field.text().strip()
        if len(text) < 2 or self.ctx.api is None:
            return
        if self._suggest_task is not None:
            self._suggest_task.cancel()
        self._suggest_task = asyncio.ensure_future(self._fetch_suggestions(text))

    async def _fetch_suggestions(self, text: str) -> None:
        try:
            suggestions = await self.ctx.api.suggestions(text)
        except asyncio.CancelledError:
            raise
        except Exception:
            return
        if self._disposed or self.field.text().strip() != text:
            return
        self.completer_model.setStringList(suggestions or [])
        if suggestions and self.field.hasFocus():
            self.completer.complete()

    def _on_suggestion(self, text: str) -> None:
        self.field.setText(text)
        self.search()

    # ------------------------------------------------------------------ search
    def _run_search(self, query: str) -> None:
        query = (query or "").strip()
        if not query:
            return
        self._last_query = query
        if self._search_task is not None:
            self._search_task.cancel()
        self.field.setText(query)
        self.loading_label.setText(f"Ищу «{query}»…")
        self.stack.setCurrentWidget(self.loading)
        self._search_task = asyncio.ensure_future(self._do_search(query))

    async def _do_search(self, query: str) -> None:
        if self.ctx.api is None:
            self.error_state.set_text(
                "Нужно войти в аккаунт",
                "Поиск в Яндекс.Музыке доступен после входа в аккаунт. "
                "Нажмите «Войти» в правом верхнем углу.",
            )
            self.stack.setCurrentWidget(self.error_state)
            self.authRequired.emit()
            return
        source = SearchSource(self.ctx, query)
        try:
            result = await source.load()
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
            self.error_state.set_text("Поиск не удался", exc.message)
            self.stack.setCurrentWidget(self.error_state)
            return
        except Exception:
            log.exception("Ошибка поиска")
            if self._disposed:
                return
            self.error_state.set_text(
                "Поиск не удался",
                "Произошла непредвиденная ошибка. Подробности записаны в лог.",
            )
            self.stack.setCurrentWidget(self.error_state)
            return
        if self._disposed:
            return
        if self.collection is None:
            self.collection = CollectionView(self.ctx, self.covers, self)
            self.collection.openItem.connect(self.openItem)
            self.collection.infoRequested.connect(self.infoRequested)
            self.collection.trackSelected.connect(self.trackSelected)
            self.stack.addWidget(self.collection)
        try:
            self.collection.set_result(result)
        except Exception:
            # Без экрана ошибки страница застревала в «Ищу…» навсегда.
            log.exception("Не удалось показать результаты поиска")
            self.error_state.set_text(
                "Не удалось показать результаты",
                "Поиск вернул данные, но при построении страницы произошла ошибка.",
            )
            self.stack.setCurrentWidget(self.error_state)
            return
        self.stack.setCurrentWidget(self.collection)
        if result.total_items == 0:
            self.ctx.notify(f"По запросу «{query}» ничего не найдено.", "info")
