"""Главное окно: боковая панель, навигация, панель информации и очередь."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSizePolicy,
    QStackedWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .. import __app_name__, __version__
from ..errors import UserError
from ..models import BrowseItem, TrackData
from ..sources import (
    AlbumSource,
    ArtistSource,
    ChartSource,
    FeedSource,
    InlineTracksSource,
    LikesSource,
    NewReleasesSource,
    OwnPlaylistsSource,
    PlaylistSource,
    PodcastsSource,
    UserPlaylistsSource,
)
from . import icons
from . import theme as ui_theme
from .auth_dialog import AuthDialog
from .bottom_bar import BottomBar
from .covers import CoverProvider
from .icons import app_icon, icon, logo_pixmap
from .info_panel import InfoPanel
from .queue_page import QueuePage
from .search_page import SearchPage
from .settings_page import SettingsPage
from .source_page import SourcePage
from .widgets import Toast, hline, icon_button
from .welcome_page import WelcomePage

log = logging.getLogger(__name__)

MAX_HISTORY = 40


@dataclass(slots=True)
class NavEntry:
    key: str
    title: str
    top: str
    requires_auth: bool
    factory: Callable[[], QWidget]


class MainWindow(QMainWindow):
    NAV_TITLES = {
        "likes": "Мне нравится",
        "playlists": "Мои плейлисты",
        "podcasts": "Подкасты и книги",
        "chart": "Чарт",
        "new": "Новинки",
        "feed": "Моя волна",
        "search": "Поиск",
        "queue": "Очередь",
        "settings": "Настройки",
    }
    PROTECTED_TOP = {"likes", "playlists", "podcasts", "chart", "new", "feed"}
    SECTION_TITLES = {
        "welcome": "YM Downloader",
        "likes": "Библиотека",
        "playlists": "Библиотека",
        "podcasts": "Библиотека",
        "chart": "Обзор",
        "new": "Обзор",
        "feed": "Обзор",
        "search": "Обзор",
        "queue": "Приложение",
        "settings": "Приложение",
    }

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.covers = CoverProvider(ctx.cover_store, self)
        self._history: list[NavEntry] = []
        self._index = -1
        self._current_page: QWidget | None = None
        self._selected_track: TrackData | None = None
        self._auth_dialog: AuthDialog | None = None
        self._shutdown_started = False
        self._shutdown_done = False
        self._bootstrapped = False
        self._last_queue_signal: tuple[int, int, int, int] | None = None
        self._nav_buttons: dict[str, QToolButton] = {}

        self.setWindowTitle(__app_name__)
        self.setWindowIcon(app_icon())
        self.setMinimumSize(1080, 720)
        self._build_ui()
        self._build_nav_entries()
        self._connect_shortcuts()
        self.ctx.set_notifier(self.toast.show_message)
        self.ctx.set_auth_changed_handler(self._on_auth_changed)
        self.ctx.set_auth_lost_handler(self._on_auth_lost)
        self.ctx.queue.add_listener(self._on_queue_event)

        self._update_account_ui()
        self._refresh_static_icons()
        self._restore_ui_state()
        self._update_queue_badge()
        if self.ctx.is_authenticated:
            self._go_top("likes", reset=True)
        else:
            self._reset_to_welcome(force=True)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("CentralArea")
        central.toast_offset = 100
        self.central = central
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_sidebar())

        right = QWidget(central)
        right.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)
        right_layout.addWidget(self._build_topbar())
        self.content_row = QWidget(right)
        content_layout = QHBoxLayout(self.content_row)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        self.stack = QStackedWidget(self.content_row)
        self.stack.setObjectName("PageStack")
        content_layout.addWidget(self.stack, 1)
        self.info_panel = InfoPanel(self.ctx, self.covers, self.content_row)
        self.info_panel.setVisible(False)
        self.info_panel.closeRequested.connect(self._close_info_panel)
        content_layout.addWidget(self.info_panel)
        right_layout.addWidget(self.content_row, 1)

        dock_area = QWidget(right)
        dock_area.setObjectName("DockArea")
        dock_area.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        dock_layout = QHBoxLayout(dock_area)
        dock_layout.setContentsMargins(18, 8, 18, 14)
        dock_layout.setSpacing(0)
        self.bottom_bar = BottomBar(self.ctx, right)
        self.bottom_bar.setObjectName("BottomBar")
        self.bottom_bar.openQueueRequested.connect(lambda: self._go_top("queue"))
        dock_layout.addWidget(self.bottom_bar)
        right_layout.addWidget(dock_area)
        root.addWidget(right, 1)
        self.setCentralWidget(central)

        self.toast = Toast(central)
        self.toast.reposition()

    def _build_sidebar(self) -> QWidget:
        sidebar = QFrame(self)
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(236)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(20, 22, 20, 18)
        layout.setSpacing(2)

        brand = QWidget(sidebar)
        brand_layout = QHBoxLayout(brand)
        brand_layout.setContentsMargins(0, 0, 0, 0)
        brand_layout.setSpacing(11)
        self.logo_label = QLabel(brand)
        self.logo_label.setFixedSize(36, 36)
        brand_layout.addWidget(self.logo_label, 0, Qt.AlignmentFlag.AlignTop)
        brand_text = QVBoxLayout()
        brand_text.setContentsMargins(0, 1, 0, 0)
        brand_text.setSpacing(1)
        brand_name = QLabel("YM", brand)
        brand_name.setObjectName("SidebarBrand")
        brand_text.addWidget(brand_name)
        brand_tagline = QLabel("ЛИЧНЫЙ АРХИВ", brand)
        brand_tagline.setObjectName("SidebarTagline")
        brand_text.addWidget(brand_tagline)
        brand_layout.addLayout(brand_text, 1)
        layout.addWidget(brand)
        layout.addSpacing(18)
        layout.addWidget(hline(sidebar))
        layout.addSpacing(10)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)

        groups = (
            ("БИБЛИОТЕКА", (("likes", "01"), ("playlists", "02"), ("podcasts", "03"))),
            ("ОБЗОР", (("chart", "04"), ("new", "05"), ("feed", "06"), ("search", "07"))),
            ("ПРИЛОЖЕНИЕ", (("queue", "08"), ("settings", "09"))),
        )
        for title, keys in groups:
            section = QLabel(title, sidebar)
            section.setObjectName("SidebarSection")
            layout.addSpacing(10)
            layout.addWidget(section)
            layout.addSpacing(3)
            for key, index in keys:
                button = QToolButton(sidebar)
                button.setObjectName("NavButton")
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
                button.setCheckable(True)
                button.setAutoRaise(False)
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.setText(f"{index}   {self.NAV_TITLES[key]}")
                button.setToolTip(self.NAV_TITLES[key])
                button.setAccessibleName(self.NAV_TITLES[key])
                button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
                button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                button.setFixedHeight(32)
                button.clicked.connect(lambda _=False, k=key: self._on_nav_clicked(k))
                self.nav_group.addButton(button)
                self._nav_buttons[key] = button
                layout.addWidget(button)
                if key == "queue":
                    badge = QLabel(button)
                    badge.setObjectName("QueueBadge")
                    badge.setFixedSize(18, 15)
                    badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
                    badge.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                    badge.move(166, 8)
                    badge.raise_()
                    badge.hide()
                    self.queue_badge = badge

        layout.addStretch(1)
        layout.addWidget(hline(sidebar))
        layout.addSpacing(12)
        archive_note = QLabel(
            "FLAC · MP3 · LRC\nФАЙЛЫ ХРАНЯТСЯ ЛОКАЛЬНО",
            sidebar,
        )
        archive_note.setObjectName("SidebarCard")
        archive_note.setWordWrap(True)
        layout.addWidget(archive_note)
        layout.addSpacing(8)
        version = QLabel(f"ВЕРСИЯ {__version__}", sidebar)
        version.setObjectName("SidebarTagline")
        layout.addWidget(version)
        return sidebar

    def _build_topbar(self) -> QWidget:
        bar = QWidget(self)
        bar.setObjectName("TopBar")
        bar.setFixedHeight(56)
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(26, 9, 26, 9)
        layout.setSpacing(10)

        self.back_button = icon_button("back", "Назад · Alt+←", size=15, button_size=30, parent=bar)
        self.back_button.clicked.connect(self.go_back)
        layout.addWidget(self.back_button)

        self.crumbs_widget = QWidget(bar)
        self.crumbs_layout = QHBoxLayout(self.crumbs_widget)
        self.crumbs_layout.setContentsMargins(2, 0, 0, 0)
        self.crumbs_layout.setSpacing(6)
        layout.addWidget(self.crumbs_widget, 1)

        self.refresh_button = icon_button(
            "refresh", "Обновить страницу · Ctrl+R", size=15, button_size=30, parent=bar
        )
        self.refresh_button.clicked.connect(self._reload_current_page)
        layout.addWidget(self.refresh_button)

        self.info_button = icon_button(
            "info", "Панель информации о треке", size=15, button_size=30, parent=bar
        )
        self.info_button.setCheckable(True)
        self.info_button.toggled.connect(self._toggle_info_panel)
        layout.addWidget(self.info_button)

        self.plus_badge = QLabel("ПЛЮС", bar)
        self.plus_badge.setObjectName("PlusBadge")
        self.plus_badge.hide()
        layout.addWidget(self.plus_badge)
        self.no_plus_badge = QLabel("БЕЗ ПЛЮСА", bar)
        self.no_plus_badge.setObjectName("WarnBadge")
        self.no_plus_badge.hide()
        layout.addWidget(self.no_plus_badge)

        self.account_button = QToolButton(bar)
        self.account_button.setObjectName("AccountButton")
        self.account_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.account_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.account_button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.account_button.clicked.connect(self._on_account_clicked)
        layout.addWidget(self.account_button)
        return bar

    def _connect_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self._focus_search)
        QShortcut(QKeySequence("Ctrl+,"), self, activated=lambda: self._go_top("settings"))
        QShortcut(QKeySequence("Ctrl+Q"), self, activated=self.close)
        QShortcut(QKeySequence("Alt+Left"), self, activated=self.go_back)
        QShortcut(QKeySequence("Ctrl+R"), self, activated=self._reload_current_page)
        QShortcut(QKeySequence("F5"), self, activated=self._reload_current_page)

    # ------------------------------------------------------------------ nav entries
    def _build_nav_entries(self) -> None:
        self._nav_entries: dict[str, NavEntry] = {
            "welcome": NavEntry(
                "welcome", "Добро пожаловать", "welcome", False, self._make_welcome_page
            ),
            "likes": NavEntry(
                "likes",
                self.NAV_TITLES["likes"],
                "likes",
                True,
                lambda: self._source_page(LikesSource),
            ),
            "playlists": NavEntry(
                "playlists",
                self.NAV_TITLES["playlists"],
                "playlists",
                True,
                lambda: self._source_page(OwnPlaylistsSource),
            ),
            "podcasts": NavEntry(
                "podcasts",
                self.NAV_TITLES["podcasts"],
                "podcasts",
                True,
                lambda: self._source_page(PodcastsSource),
            ),
            "chart": NavEntry(
                "chart",
                self.NAV_TITLES["chart"],
                "chart",
                True,
                lambda: self._source_page(ChartSource),
            ),
            "new": NavEntry(
                "new",
                self.NAV_TITLES["new"],
                "new",
                True,
                lambda: self._source_page(NewReleasesSource),
            ),
            "feed": NavEntry(
                "feed",
                self.NAV_TITLES["feed"],
                "feed",
                True,
                lambda: self._source_page(FeedSource),
            ),
            "search": NavEntry(
                "search", self.NAV_TITLES["search"], "search", False, self._make_search_page
            ),
            "queue": NavEntry(
                "queue", self.NAV_TITLES["queue"], "queue", False, self._make_queue_page
            ),
            "settings": NavEntry(
                "settings",
                self.NAV_TITLES["settings"],
                "settings",
                False,
                self._make_settings_page,
            ),
        }

    def _source_page(self, source_cls, *args, **kwargs) -> SourcePage:
        source = source_cls(self.ctx, *args, **kwargs)
        return SourcePage(self.ctx, self.covers, source)

    def _make_welcome_page(self) -> WelcomePage:
        page = WelcomePage(self.ctx)
        page.loginRequested.connect(self.open_login)
        page.settingsRequested.connect(lambda: self._go_top("settings"))
        page.queueRequested.connect(lambda: self._go_top("queue"))
        return page

    def _make_search_page(self) -> SearchPage:
        return SearchPage(self.ctx, self.covers)

    def _make_queue_page(self) -> QueuePage:
        return QueuePage(self.ctx)

    def _make_settings_page(self) -> SettingsPage:
        return SettingsPage(self.ctx)

    # ------------------------------------------------------------------ history
    def _on_nav_clicked(self, key: str) -> None:
        if key in self.PROTECTED_TOP and not self.ctx.is_authenticated:
            if not self._is_welcome:
                self.ctx.notify("Для этого раздела войдите в аккаунт Яндекс.Музыки.", "warning")
            self._reset_to_welcome()
            self._sync_nav("welcome")
            return
        self._go_top(key)

    def _go_top(self, key: str, *, reset: bool = False) -> None:
        entry = self._nav_entries.get(key)
        if entry is None:
            return
        if entry.requires_auth and not self.ctx.is_authenticated:
            self._reset_to_welcome()
            self._sync_nav("welcome")
            return
        if not reset and self._index >= 0:
            current = self._history[self._index]
            if current.key == key:
                self._sync_nav(key)
                page = self._current_page
                if key == "search" and isinstance(page, SearchPage):
                    page.focus_search()
                elif hasattr(page, "reload"):
                    page.reload()
                return
        if reset:
            self._history = [entry]
            self._index = 0
            self._build_current()
        else:
            self._navigate(entry)

    def _navigate(self, entry: NavEntry) -> None:
        if entry.requires_auth and not self.ctx.is_authenticated:
            self._reset_to_welcome()
            return
        del self._history[self._index + 1 :]
        self._history.append(entry)
        self._index = len(self._history) - 1
        if len(self._history) > MAX_HISTORY:
            drop = len(self._history) - MAX_HISTORY
            del self._history[:drop]
            self._index -= drop
        self._build_current()

    def _build_current(self) -> None:
        if not (0 <= self._index < len(self._history)):
            return
        entry = self._history[self._index]
        try:
            page = entry.factory()
        except Exception:
            log.exception("Не удалось построить страницу %s", entry.key)
            self.ctx.notify("Не удалось открыть страницу. Подробности в логе.", "error")
            if entry.key != "welcome":
                self._reset_to_welcome()
            return
        self._install_page(page, entry)
        self._sync_nav(entry.top)
        self._update_history_buttons()
        self._update_breadcrumbs()
        self._update_window_title()

    def _install_page(self, page: QWidget, entry: NavEntry) -> None:
        previous = self._current_page
        if previous is not None:
            try:
                dispose = getattr(previous, "dispose", None)
                if callable(dispose):
                    dispose()
            except Exception:
                log.exception("Ошибка освобождения страницы")
            self.stack.removeWidget(previous)
            previous.deleteLater()
            self._current_page = None
        self._selected_track = None
        if self.info_panel.isVisible():
            self.info_panel.set_track(None)

        self._current_page = page
        self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)
        self._connect_page(page)
        self.refresh_button.setEnabled(hasattr(page, "reload"))
        start = getattr(page, "start", None)
        if callable(start):
            start()

    def _connect_page(self, page: QWidget) -> None:
        connections = {
            "openItem": self._open_item,
            "infoRequested": self._open_info,
            "trackSelected": self._on_track_selected,
            "authRequired": self.open_login,
            "loaded": self._on_page_loaded,
            "loginRequested": self.open_login,
            "settingsRequested": lambda: self._go_top("settings"),
            "queueRequested": lambda: self._go_top("queue"),
            "themeChanged": self.apply_theme,
            "cacheCleared": self._on_cache_cleared,
            "loggedOut": self._on_logged_out,
            # Кнопки «похожих треков» в боковой панели: показываем трек
            # в этой же панели (раньше сигнал не был подключён ни разу).
            "similarSelected": self._open_info,
        }
        for name, handler in connections.items():
            signal = getattr(page, name, None)
            if signal is not None and hasattr(signal, "connect"):
                try:
                    signal.connect(handler)
                except (TypeError, RuntimeError):
                    log.exception("Не удалось подключить сигнал %s", name)

    def go_back(self) -> None:
        if self._index <= 0:
            return
        self._jump_to(self._index - 1)

    def _jump_to(self, index: int) -> None:
        if not (0 <= index < len(self._history)):
            return
        entry = self._history[index]
        if entry.requires_auth and not self.ctx.is_authenticated:
            self._reset_to_welcome()
            return
        self._index = index
        self._build_current()

    def _update_history_buttons(self) -> None:
        self.back_button.setEnabled(self._index > 0)

    def _update_breadcrumbs(self) -> None:
        while self.crumbs_layout.count():
            item = self.crumbs_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        if not (0 <= self._index < len(self._history)):
            return
        current = self._history[self._index]
        start = self._index
        while start > 0 and self._history[start - 1].top == current.top:
            start -= 1
        crumbs = self._history[start : self._index + 1]
        if not crumbs:
            return
        if len(crumbs) == 1:
            # Заголовок страницы уже показан в hero-блоке — не дублируем его
            # в верхней панели, а показываем название раздела.
            section = self.SECTION_TITLES.get(crumbs[0].top, "")
            if section:
                label = QLabel(section.upper(), self.crumbs_widget)
                label.setObjectName("CrumbSection")
                self.crumbs_layout.addWidget(label)
            self.crumbs_layout.addStretch(1)
            return
        visible: list[tuple[int, NavEntry]] = []
        if len(crumbs) > 4:
            visible.append((start, crumbs[0]))
            visible.append((-1, NavEntry("", "…", "", False, lambda: None)))
            # append, а не extend: extend расплющивал кортеж в список пар,
            # и распаковка `for position, (history_index, crumb)` падала
            # с TypeError на любой цепочке глубже четырёх страниц.
            visible.append((start + len(crumbs) - 2, crumbs[-2]))
            visible.append((self._index, crumbs[-1]))
        else:
            visible = [(start + i, crumb) for i, crumb in enumerate(crumbs)]

        for position, (history_index, crumb) in enumerate(visible):
            if position:
                separator = QLabel("›", self.crumbs_widget)
                separator.setObjectName("Faint")
                separator.setStyleSheet("padding: 0 1px;")
                self.crumbs_layout.addWidget(separator)
            if history_index < 0:
                ellipsis = QLabel("…", self.crumbs_widget)
                ellipsis.setObjectName("Faint")
                self.crumbs_layout.addWidget(ellipsis)
                continue
            if history_index == self._index:
                label = QLabel(self._short_crumb(crumb.title), self.crumbs_widget)
                label.setObjectName("CrumbCurrent")
                label.setToolTip(crumb.title)
                self.crumbs_layout.addWidget(label)
            else:
                button = QToolButton(self.crumbs_widget)
                button.setObjectName("CrumbButton")
                button.setText(self._short_crumb(crumb.title))
                button.setToolTip(crumb.title)
                button.setCursor(Qt.CursorShape.PointingHandCursor)
                button.clicked.connect(lambda _=False, i=history_index: self._jump_to(i))
                self.crumbs_layout.addWidget(button)
        self.crumbs_layout.addStretch(1)

    @staticmethod
    def _short_crumb(text: str, limit: int = 28) -> str:
        text = (text or "").strip()
        if len(text) <= limit:
            return text
        return text[: limit - 1].rstrip() + "…"

    def _sync_nav(self, top: str) -> None:
        if top in self._nav_buttons:
            button = self._nav_buttons[top]
            if not button.isChecked():
                button.setChecked(True)
            button.setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            self._clear_nav_checks()
        self._refresh_nav_icons()

    def _clear_nav_checks(self) -> None:
        self.nav_group.setExclusive(False)
        for button in self._nav_buttons.values():
            button.setChecked(False)
        self.nav_group.setExclusive(True)

    def _update_window_title(self) -> None:
        if 0 <= self._index < len(self._history):
            entry = self._history[self._index]
            if entry.key == "welcome":
                self.setWindowTitle(__app_name__)
            else:
                self.setWindowTitle(f"{entry.title} — {__app_name__}")
        else:
            self.setWindowTitle(__app_name__)

    def _on_page_loaded(self, title: str) -> None:
        if self.sender() is not self._current_page:
            return
        if not (0 <= self._index < len(self._history)):
            return
        title = (title or "").strip()
        if title and self._history[self._index].title != title:
            self._history[self._index].title = title
            self._update_breadcrumbs()
            self._update_window_title()

    def _focus_search(self) -> None:
        if self._index >= 0 and self._history[self._index].key != "search":
            self._go_top("search")
        page = self._current_page
        if isinstance(page, SearchPage):
            page.focus_search()

    # ------------------------------------------------------------------ source drill-down
    def _open_item(self, item: BrowseItem) -> None:
        if not self.ctx.is_authenticated:
            self.ctx.notify("Войдите в аккаунт, чтобы открывать музыку.", "warning")
            self.open_login()
            return
        if item is None:
            return
        top = self._history[self._index].top if self._index >= 0 else "likes"
        kind = item.kind
        factory: Callable[[], QWidget] | None = None
        try:
            if kind in ("album", "podcast", "audiobook"):
                album_id = item.id
                title = item.title
                factory = lambda: self._source_page(AlbumSource, album_id, title)
            elif kind == "artist":
                artist_id = item.id
                title = item.title
                factory = lambda: self._source_page(ArtistSource, artist_id, title)
            elif kind == "playlist":
                uid = item.payload.get("uid")
                playlist_kind = item.payload.get("kind")
                if uid is None or playlist_kind is None:
                    parts = item.id.split(":", 1)
                    uid = parts[0] if parts else ""
                    playlist_kind = parts[1] if len(parts) > 1 else ""
                title = item.title
                factory = lambda: self._source_page(PlaylistSource, uid, playlist_kind, title)
            elif kind == "user":
                uid = item.payload.get("uid") or item.id
                title = item.title
                factory = lambda: self._source_page(UserPlaylistsSource, uid, title)
            elif kind == "track_list":
                tracks = list(item.tracks)
                title = item.title
                subtitle = item.subtitle
                factory = lambda: self._source_page(InlineTracksSource, title, tracks, subtitle)
        except Exception:
            log.exception("Не удалось открыть элемент %s", kind)
        if factory is None:
            self.ctx.notify("Этот элемент пока нельзя открыть в приложении.", "warning")
            return
        entry = NavEntry(
            key=f"{kind}:{item.id}",
            title=item.title or self.NAV_TITLES.get(top, "Раздел"),
            top=top,
            requires_auth=True,
            factory=factory,
        )
        self._navigate(entry)

    # ------------------------------------------------------------------ track info
    def _on_track_selected(self, track: TrackData) -> None:
        if track is None:
            return
        self._selected_track = track
        if self.info_panel.isVisible():
            self.info_panel.set_track(track)

    def _open_info(self, track: TrackData) -> None:
        if track is None:
            return
        self._selected_track = track
        if self.info_button.isChecked():
            self.info_panel.set_track(track)
        else:
            self.info_button.setChecked(True)

    def _toggle_info_panel(self, checked: bool) -> None:
        self.info_panel.setVisible(checked)
        self._refresh_info_icon()
        if checked:
            self.info_panel.set_track(self._selected_track)
        self._save_ui_state()

    def _close_info_panel(self) -> None:
        self.info_button.setChecked(False)

    # ------------------------------------------------------------------ account
    def _on_account_clicked(self) -> None:
        if not self.ctx.is_authenticated:
            self.open_login()
            return
        menu = QMenu(self)
        c = ui_theme.current_colors()
        account = self.ctx.account
        header = QAction(account.pretty_name, menu)
        header.setEnabled(False)
        menu.addAction(header)
        status_parts = []
        if account.login:
            status_parts.append(f"@{account.login}")
        status_parts.append("Яндекс Плюс" if account.has_plus else "без Плюса")
        if account.region:
            status_parts.append(f"регион {account.region}")
        status = QAction(" · ".join(status_parts), menu)
        status.setEnabled(False)
        menu.addAction(status)
        menu.addSeparator()
        refresh = QAction(icon("refresh", c["text"], 16), "Обновить данные аккаунта", menu)
        refresh.triggered.connect(self._refresh_account)
        menu.addAction(refresh)
        settings = QAction(icon("settings", c["text"], 16), "Настройки", menu)
        settings.triggered.connect(lambda: self._go_top("settings"))
        menu.addAction(settings)
        menu.addSeparator()
        logout = QAction(icon("logout", c["danger"], 16), "Выйти из аккаунта", menu)
        logout.triggered.connect(self._logout)
        menu.addAction(logout)
        menu.exec(self.account_button.mapToGlobal(QPoint(0, self.account_button.height() + 4)))

    def _update_account_ui(self) -> None:
        c = ui_theme.current_colors()
        authed = self.ctx.is_authenticated
        account = self.ctx.account
        if authed:
            name = account.pretty_name
            self.account_button.setText(name.upper() if len(name) <= 24 else name[:23].upper() + "…")
            self.account_button.setToolTip(
                "\n".join(
                    part
                    for part in (
                        name,
                        f"@{account.login}" if account.login else "",
                        "Яндекс Плюс активен" if account.has_plus else "Без Яндекс Плюса — только превью",
                        f"Регион: {account.region}" if account.region else "",
                    )
                    if part
                )
            )
            self.plus_badge.setVisible(account.has_plus)
            self.no_plus_badge.setVisible(not account.has_plus)
        else:
            self.account_button.setText("ВОЙТИ")
            self.account_button.setToolTip("Войти в Яндекс.Музыку")
            self.plus_badge.hide()
            self.no_plus_badge.hide()
        self._refresh_info_icon()

    def open_login(self) -> None:
        if self._auth_dialog is not None:
            self._auth_dialog.raise_()
            self._auth_dialog.activateWindow()
            return
        dialog = AuthDialog(self.ctx, self)
        dialog.setWindowModality(Qt.WindowModality.WindowModal)
        self._auth_dialog = dialog
        dialog.finished.connect(self._on_auth_dialog_finished)
        dialog.open()

    def _on_auth_dialog_finished(self, result: int) -> None:
        dialog = self._auth_dialog
        self._auth_dialog = None
        if dialog is not None:
            dialog.deleteLater()
        if result == QDialog.DialogCode.Accepted and self.ctx.is_authenticated:
            self._update_account_ui()
            if self._is_welcome:
                self._go_top("likes", reset=True)
        elif not self.ctx.is_authenticated and not self._is_welcome:
            current = self._history[self._index] if self._index >= 0 else None
            if current is not None and current.requires_auth:
                self._reset_to_welcome()

    def _refresh_account(self) -> None:
        asyncio.ensure_future(self._refresh_account_async())

    async def _refresh_account_async(self) -> None:
        self.account_button.setEnabled(False)
        try:
            await self.ctx.refresh_account()
            self.ctx.notify("Данные аккаунта обновлены.", "success")
        except asyncio.CancelledError:
            raise
        except UserError as exc:
            self.ctx.notify(exc.message, "error")
        except Exception:
            log.exception("Не удалось обновить аккаунт")
            self.ctx.notify("Не удалось обновить данные аккаунта. Подробности в логе.", "error")
        finally:
            self.account_button.setEnabled(True)
            self._update_account_ui()

    def _logout(self) -> None:
        answer = QMessageBox.question(
            self,
            "Выйти из аккаунта",
            "Активные загрузки будут отменены, а сохранённый токен удалён с этого компьютера.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.ctx.logout()

    def _on_auth_changed(self) -> None:
        self._update_account_ui()
        if self.ctx.is_authenticated:
            if self._is_welcome:
                self._go_top("likes", reset=True)
            return
        page = self._current_page
        if isinstance(page, SettingsPage):
            page.refresh_account()
            return
        if not self._is_welcome:
            self._reset_to_welcome()

    def _on_auth_lost(self) -> None:
        self.ctx.clear_token()
        self._update_account_ui()
        if not self._is_welcome:
            self._reset_to_welcome()
        if self._auth_dialog is not None:
            self._auth_dialog.reject()

    def _on_logged_out(self) -> None:
        self._on_auth_changed()

    # ------------------------------------------------------------------ welcome/auth pages
    @property
    def _is_welcome(self) -> bool:
        return bool(self._index >= 0 and self._history[self._index].key == "welcome")

    def _reset_to_welcome(self, *, force: bool = False) -> None:
        if self._is_welcome and not force:
            self._update_account_ui()
            return
        self._history = [self._nav_entries["welcome"]]
        self._index = 0
        self._build_current()

    # ------------------------------------------------------------------ info / theme
    def _refresh_info_icon(self) -> None:
        c = ui_theme.current_colors()
        self.info_button.setIcon(
            icon("info", c["accent_deep"] if self.info_button.isChecked() else c["muted"], 16)
        )

    def _refresh_nav_icons(self) -> None:
        # Навигация текстово-номерная; иконки намеренно не используются.
        for button in self._nav_buttons.values():
            button.style().unpolish(button)
            button.style().polish(button)

    def _refresh_static_icons(self) -> None:
        c = ui_theme.current_colors()
        self.logo_label.setPixmap(logo_pixmap(36, c["name"], 0))
        self.back_button.setIcon(icon("back", c["muted"], 15))
        self.refresh_button.setIcon(icon("refresh", c["muted"], 15))
        self._refresh_nav_icons()
        self._refresh_info_icon()
        self.bottom_bar.apply_theme()
        self._update_account_ui()

    def apply_theme(self, theme_name: str) -> None:
        app = QApplication.instance()
        if app is None:
            return
        icons.clear_cache()
        ui_theme.apply_theme(app, theme_name)
        self._refresh_static_icons()
        self._rebuild_info_panel()
        if 0 <= self._index < len(self._history):
            entry = self._history[self._index]
            page = entry.factory()
            # Фабрика может вернуть уже показанную страницу (например, при
            # повторном применении темы): не удаляем её как «предыдущую».
            if page is not self._current_page:
                self._install_page(page, entry)
            self._update_breadcrumbs()
        self._save_ui_state()

    def _rebuild_info_panel(self) -> None:
        was_visible = self.info_panel.isVisible()
        try:
            self.info_panel.dispose()
        except Exception:
            log.exception("Не удалось освободить панель информации")
        parent_layout = self.content_row.layout()
        parent_layout.removeWidget(self.info_panel)
        self.info_panel.deleteLater()
        self.info_panel = InfoPanel(self.ctx, self.covers, self.content_row)
        self.info_panel.setVisible(was_visible)
        self.info_panel.closeRequested.connect(self._close_info_panel)
        parent_layout.addWidget(self.info_panel)
        if was_visible:
            self.info_panel.set_track(self._selected_track)

    def _on_cache_cleared(self) -> None:
        self.covers.clear_memory()
        self._selected_track = None
        if self.info_panel.isVisible():
            self.info_panel.set_track(None)
        if 0 <= self._index < len(self._history):
            entry = self._history[self._index]
            page = entry.factory()
            self._install_page(page, entry)
        self.ctx.notify("Кэш обложек и метаданных сброшен.", "info")

    # ------------------------------------------------------------------ queue
    def _on_queue_event(self, event, task) -> None:
        from ..queue import QueueEvent

        if event not in (
            QueueEvent.STATS,
            QueueEvent.TASK_ADDED,
            QueueEvent.TASK_REMOVED,
            QueueEvent.RESUMED_ALL,
            QueueEvent.PAUSED_ALL,
        ):
            return
        self._update_queue_badge()

    def _update_queue_badge(self) -> None:
        stats = self.ctx.queue.stats()
        signature = (stats.total, stats.active, stats.error, stats.finished)
        if signature == self._last_queue_signal:
            return
        self._last_queue_signal = signature
        button = self._nav_buttons.get("queue")
        if button is None:
            return
        active = stats.active
        badge = getattr(self, "queue_badge", None)
        if badge is not None:
            if active:
                badge.setText(str(active if active < 100 else 99))
                badge.show()
                badge.raise_()
            elif stats.error:
                badge.setText("!")
                badge.show()
                badge.raise_()
            else:
                badge.hide()
        parts = [f"Всего: {stats.total}"]
        if active:
            parts.append(f"активных: {active}")
        if stats.error:
            parts.append(f"ошибок: {stats.error}")
        if stats.done or stats.skipped:
            parts.append(f"готово: {stats.finished}")
        button.setToolTip(" · ".join(parts) if stats.total else "Очередь загрузок")

    # ------------------------------------------------------------------ reload
    def _reload_current_page(self) -> None:
        page = self._current_page
        if page is None:
            return
        reload = getattr(page, "reload", None)
        if callable(reload):
            reload()
            return
        if 0 <= self._index < len(self._history):
            entry = self._history[self._index]
            replacement = entry.factory()
            self._install_page(replacement, entry)

    # ------------------------------------------------------------------ state
    def _settings(self):
        from PySide6.QtCore import QSettings

        return QSettings("YM Downloader", "YM Downloader")

    def _restore_ui_state(self) -> None:
        settings = self._settings()
        restored = False
        geometry = settings.value("window/geometry")
        if geometry is not None:
            try:
                restored = bool(self.restoreGeometry(geometry))
            except (TypeError, ValueError):
                restored = False
        if not restored:
            screen = QApplication.primaryScreen()
            if screen is not None:
                available = screen.availableGeometry()
                width = min(1360, max(1060, int(available.width() * 0.86)))
                height = min(900, max(700, int(available.height() * 0.86)))
                self.resize(width, height)
                self.move(
                    available.center().x() - width // 2,
                    available.center().y() - height // 2,
                )
        info_visible = settings.value("ui/info_panel", False, type=bool)
        self.info_button.setChecked(bool(info_visible))

    def _save_ui_state(self) -> None:
        settings = self._settings()
        settings.setValue("window/geometry", self.saveGeometry())
        settings.setValue("ui/info_panel", self.info_button.isChecked())

    # ------------------------------------------------------------------ lifecycle
    async def bootstrap(self) -> None:
        if self._bootstrapped:
            return
        self._bootstrapped = True
        try:
            await self.ctx.start()
        except Exception:
            log.exception("Не удалось запустить планировщик очереди")
        if self.ctx.token is None:
            return
        try:
            account = await self.ctx.validate_saved_token()
        except Exception:
            log.exception("Ошибка фоновой проверки токена")
            return
        if account is None:
            if not self.ctx.is_authenticated:
                self._update_account_ui()
                self._reset_to_welcome()
            return
        self._update_account_ui()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self._save_ui_state()
        if self._shutdown_done:
            event.accept()
            return
        event.ignore()
        if self._shutdown_started:
            return
        self._shutdown_started = True
        if self._auth_dialog is not None:
            try:
                self._auth_dialog.reject()
            except Exception:
                pass
        self.toast.show_message("Завершаю работу…", "info", 2000)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            # Приложение закрывают вне работающего asyncio-цикла
            # (например, в тестах) — не создаём «висящую» корутину.
            self._shutdown_done = True
            event.accept()
            return
        loop.create_task(self._shutdown_async())

    async def _shutdown_async(self) -> None:
        loop = asyncio.get_running_loop()
        fallback = loop.call_later(8.0, QApplication.quit)
        try:
            await asyncio.wait_for(self.ctx.shutdown(), timeout=6.5)
        except asyncio.TimeoutError:
            log.warning("Завершение заняло слишком много времени")
        except Exception:
            log.exception("Ошибка при завершении приложения")
        finally:
            fallback.cancel()
            self._shutdown_done = True
            QTimer.singleShot(0, QApplication.quit)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "toast") and self.toast.isVisible():
            self.toast.reposition()
