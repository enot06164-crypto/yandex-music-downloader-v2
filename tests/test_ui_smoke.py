"""Offscreen-проверки интерфейса: страницы, навигация, панель информации."""

from __future__ import annotations

import asyncio
import weakref

import pytest
import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

from ymdownloader.auth import TokenData
from ymdownloader.config import Config
from ymdownloader.context import AppContext
from ymdownloader.models import AccountInfo, BrowseItem, Section, SourceResult, TrackData
from ymdownloader.sources import Source
from ymdownloader.ui import icons, theme
from ymdownloader.ui.covers import CoverProvider
from ymdownloader.ui.info_panel import InfoPanel
from ymdownloader.ui.main_window import MainWindow, NavEntry
from ymdownloader.ui.queue_page import (
    COL_ALBUM,
    COL_NOTE,
    COL_QUALITY,
    COL_SIZE,
    QueuePage,
)
from ymdownloader.ui.search_page import SearchPage
from ymdownloader.ui.settings_page import SettingsPage
from ymdownloader.ui.source_page import SourcePage
from ymdownloader.ui.welcome_page import WelcomePage


@pytest.fixture
def app_context(config: Config):
    ctx = AppContext(config)
    try:
        yield ctx
    finally:
        ctx.cache.close()


@pytest.fixture(autouse=True)
def _apply_theme(qapp):
    icons.clear_cache()
    theme.apply_theme(qapp, "dark")
    yield
    icons.clear_cache()


@pytest.fixture
def tracks() -> list[TrackData]:
    return [
        TrackData(
            id=str(1000 + index),
            title=f"Тестовый трек {index + 1}",
            artists="Тестовый исполнитель",
            album="Тестовый альбом",
            album_artist="Тестовый исполнитель",
            duration_ms=180_000 + index * 1000,
            year=2024,
            genre="Pop",
            isrc=f"RUTEST{index:06d}",
            num=index + 1,
            track_total=10,
            disc=1,
            disc_total=1,
            lyrics_available=index == 0,
        )
        for index in range(10)
    ]


def test_static_pages_construct(qtbot, app_context: AppContext) -> None:
    app = QApplication.instance()

    welcome = WelcomePage(app_context)
    qtbot.addWidget(welcome)
    welcome.show()
    assert welcome.login_button.isVisible()
    assert "Войти" in welcome.login_button.text()

    settings = SettingsPage(app_context)
    qtbot.addWidget(settings)
    settings.show()
    assert settings.quality_combo.count() == 3
    assert settings.theme_combo.count() == 2
    assert settings.folder_edit.text()

    queue = QueuePage(app_context)
    qtbot.addWidget(queue)
    queue.show()
    assert queue.empty.isVisible()
    assert queue.table.isHidden()

    covers = CoverProvider(app_context.cover_store)
    search = SearchPage(app_context, covers)
    qtbot.addWidget(search)
    search.show()
    assert search.field.placeholderText()
    assert search.search_button.isVisible()

    theme.apply_theme(app, "light")
    assert theme.current_colors()["name"] == "light"
    theme.apply_theme(app, "dark")
    assert theme.current_colors()["name"] == "dark"


class FakeSource(Source):
    cache_key = None

    def __init__(self, ctx, result: SourceResult):
        super().__init__(ctx)
        self.result = result

    async def fetch(self) -> SourceResult:
        return self.result


class DummyAPI:
    has_plus = True

    async def quality_details(self, track_id: str):
        return {
            "items": [
                {"label": "FLAC · lossless", "available": True, "codec": "flac"},
                {"label": "MP3 · 320 кбит/с", "available": True, "codec": "mp3"},
            ],
            "has_lossless": True,
        }

    async def track_similar(self, track_id: str):
        return []


def test_navigation_info_and_logout(qtbot, app_context: AppContext, tracks: list[TrackData]) -> None:
    app = QApplication.instance()
    ctx = app_context
    window = MainWindow(ctx)
    qtbot.addWidget(window)
    window.resize(1180, 760)
    window.show()

    items = [
        BrowseItem(
            kind="album",
            id="501",
            title="Альбом для перехода",
            subtitle="Тестовый исполнитель",
            meta="Альбом · 2024 · 10 треков",
        ),
        BrowseItem(
            kind="track_list",
            id="list-1",
            title="Подборка треков",
            subtitle="Готовая подборка",
            tracks=tracks[:3],
        ),
    ]
    parent_result = SourceResult(
        title="Мне нравится",
        subtitle="10 треков · тест",
        sections=[
            Section(key="tracks", title="Треки", kind="tracks", tracks=tracks),
            Section(key="items", title="Карточки", kind="items", items=items),
        ],
    )
    child_result = SourceResult(
        title="Альбом для перехода",
        subtitle="Тестовый исполнитель · 2024",
        sections=[Section(key="tracks", title="Треки", kind="tracks", tracks=tracks[2:8])],
    )

    def factory(result: SourceResult):
        return SourcePage(ctx, window.covers, FakeSource(ctx, result))

    ctx.token = TokenData(access_token="fake", expires_in=3600)
    ctx.api = DummyAPI()
    ctx.account = AccountInfo(uid=1, login="tester", display_name="Тестовый", has_plus=True)
    window._update_account_ui()

    async def scenario() -> None:
        window._history = []
        window._index = -1
        window._navigate(
            NavEntry("likes", "Мне нравится", "likes", False, lambda: factory(parent_result))
        )
        app.processEvents()
        await asyncio.sleep(0.05)

        page = window._current_page
        assert isinstance(page, SourcePage)
        assert page.collection is not None
        assert page.collection.tabs.count() == 2
        assert page.collection._models[0].rowCount() == 10
        parent_ref = weakref.ref(page)

        window._navigate(
            NavEntry(
                "album:501",
                "Альбом для перехода",
                "likes",
                False,
                lambda: factory(child_result),
            )
        )
        app.processEvents()
        await asyncio.sleep(0.05)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()

        assert [entry.key for entry in window._history] == ["likes", "album:501"]
        assert not shiboken6.isValid(parent_ref())
        assert window.stack.count() == 1

        window.go_back()
        app.processEvents()
        await asyncio.sleep(0.05)
        assert window._index == 0
        assert isinstance(window._current_page, SourcePage)
        assert window._current_page.collection._models[0].rowCount() == 10

        window._open_info(tracks[0])
        await asyncio.sleep(0.05)
        assert window.info_panel.isVisible()
        assert window.info_panel.title_label.text() == tracks[0].title
        assert window.info_panel.quality_layout.count() >= 1

        window._open_info(tracks[1])
        await asyncio.sleep(0.02)
        assert window.info_panel.title_label.text() == tracks[1].title

        ctx.logout()
        await asyncio.sleep(0.02)
        assert isinstance(window._current_page, WelcomePage)
        assert [entry.key for entry in window._history] == ["welcome"]
        assert not ctx.is_authenticated

        await ctx.shutdown()

    asyncio.run(scenario())


def test_queue_columns_follow_page_width(qtbot, app_context: AppContext) -> None:
    """В широком окне видны все колонки, в узком — второстепенные скрываются."""
    app = QApplication.instance()
    page = QueuePage(app_context)
    qtbot.addWidget(page)
    page.resize(1200, 760)
    page.show()
    app.processEvents()

    assert not page.table.isColumnHidden(COL_ALBUM)
    assert not page.table.isColumnHidden(COL_QUALITY)
    assert not page.table.isColumnHidden(COL_SIZE)
    assert not page.table.isColumnHidden(COL_NOTE)

    page.resize(560, 760)
    app.processEvents()

    assert page.table.isColumnHidden(COL_ALBUM)
    assert page.table.isColumnHidden(COL_QUALITY)
    assert page.table.isColumnHidden(COL_SIZE)
    assert page.table.isColumnHidden(COL_NOTE)


def test_info_panel_long_similar_keeps_cover_centered(
    qtbot, app_context: AppContext
) -> None:
    """Длинные подписи похожих треков не раздвигают панель и не сдвигают обложку."""
    app = QApplication.instance()
    ctx = app_context
    ctx.api = DummyAPI()
    panel = InfoPanel(ctx, CoverProvider(ctx.cover_store))
    qtbot.addWidget(panel)
    panel.resize(336, 620)
    panel.show()
    app.processEvents()

    long_title = "Очень длинное название похожего трека, которое не влезает в панель"
    similar = [
        TrackData(id=f"sim-{index}", title=long_title, artists="Очень длинный исполнитель")
        for index in range(6)
    ]

    async def scenario() -> None:
        panel.set_track(TrackData(id="info-1", title="Трек", artists="Исполнитель"))
        await asyncio.sleep(0.02)

    asyncio.run(scenario())
    panel._populate_similar(similar)
    app.processEvents()

    assert panel.content.width() <= panel.width()
    assert panel.cover.x() >= 0
    assert panel.cover.geometry().right() < panel.content.width()
    center = panel.cover.x() + panel.cover.width() / 2
    assert abs(center - panel.content.width() / 2) <= 2

    buttons = panel.similar_box.findChildren(QPushButton)
    assert len(buttons) == len(similar)
    assert all(button.width() <= panel.content.width() for button in buttons)
    assert all("…" in button.text() for button in buttons)


def test_deep_breadcrumbs_no_crash(qtbot, app_context: AppContext) -> None:
    """Цепочка навигации глубже 4 страниц строит свёрнутые крошки без падения.

    Раньше visible.extend((индекс, entry)) расплющивал кортеж в список пар,
    и распаковка в цикле падала с TypeError — страница открывалась,
    но хлебные крошки ломали отрисовку.
    """
    app = QApplication.instance()
    ctx = app_context
    window = MainWindow(ctx)
    qtbot.addWidget(window)
    window.resize(1180, 760)
    window.show()

    ctx.token = TokenData(access_token="fake", expires_in=3600)
    ctx.api = DummyAPI()
    ctx.account = AccountInfo(uid=1, login="tester", display_name="Тестовый", has_plus=True)
    window._update_account_ui()

    async def scenario() -> None:
        window._history = []
        window._index = -1
        window._navigate(
            NavEntry("likes", "Мне нравится", "likes", False, QWidget)
        )
        for number in range(5):
            window._navigate(
                NavEntry(
                    f"album:{number}", f"Длинное название альбома {number}", "likes", False, QWidget
                )
            )
        app.processEvents()
        assert window._index == 5
        # Свёртка: первый раздел, «…», предпоследний и текущий + 3 разделителя.
        assert window.crumbs_layout.count() >= 6
        texts = []
        for i in range(window.crumbs_layout.count()):
            widget = window.crumbs_layout.itemAt(i).widget()
            if isinstance(widget, QLabel):
                texts.append(widget.text())
        assert "…" in texts
        assert any("альбома 4" in text for text in texts)

    asyncio.run(scenario())


def test_item_tile_delegate_paints_hovered_card(qapp, qtbot) -> None:
    """Наведение на карточку не должно падать при отрисовке кнопки воспроизведения."""
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QPainter, QPixmap, QStandardItem, QStandardItemModel
    from PySide6.QtWidgets import QStyle, QStyleOptionViewItem

    from ymdownloader.ui.collection import ItemTileDelegate

    model = QStandardItemModel()
    item = QStandardItem("Плейлист")
    item.setData("Исполнитель", Qt.ItemDataRole.UserRole + 1)
    item.setData("12 треков", Qt.ItemDataRole.UserRole + 2)
    model.appendRow(item)

    delegate = ItemTileDelegate()
    pixmap = QPixmap(212, 276)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    try:
        option = QStyleOptionViewItem()
        option.rect = QRect(0, 0, 212, 276)
        option.state = QStyle.StateFlag.State_MouseOver
        option.font = qapp.font()
        delegate.paint(painter, option, model.index(0, 0))
    finally:
        painter.end()

    assert not pixmap.isNull()
