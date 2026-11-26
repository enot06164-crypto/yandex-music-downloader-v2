"""Отображение результата источника: шапка, вкладки разделов, таблицы и карточки."""

from __future__ import annotations

import asyncio
import logging
from typing import Sequence

from PySide6.QtCore import QModelIndex, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QColor,
    QFont,
    QFontMetrics,
    QGuiApplication,
    QPainter,
    QPainterPath,
    QLinearGradient,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListView,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QStyledItemDelegate,
    QStyle,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..errors import UserError
from ..models import BrowseItem, Section, SourceResult, TrackData, tracks_word
from ..sources import AlbumSource, PlaylistSource
from . import theme
from .covers import CoverProvider
from .icons import icon
from .track_model import TrackTableModel
from .track_table import TrackTable
from .widgets import CoverLabel, EmptyState, hline, make_button

log = logging.getLogger(__name__)

ITEM_URI_ROLE = Qt.ItemDataRole.UserRole + 3
ITEM_INDEX_ROLE = Qt.ItemDataRole.UserRole + 4


class ItemTileDelegate(QStyledItemDelegate):
    """Карточка альбома/плейлиста — каталожная карточка, без «мягких» карточек."""

    def sizeHint(self, option, index) -> QSize:  # noqa: N802
        return QSize(224, 306)

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        c = theme.current_colors()
        painter.save()
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = QRect(option.rect).adjusted(3, 3, -3, -3)
            selected = bool(option.state & QStyle.StateFlag.State_Selected)
            hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
            painter.fillRect(rect, QColor(c["hover"] if hovered and not selected else c["panel"]))
            border = QColor(c["accent"]) if selected else QColor(c["border"])
            painter.setPen(QPen(border, 2 if selected else 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(rect.adjusted(0.5, 0.5, -0.5, -0.5))

            # Каталожный номер
            index_text = f"{int(index.row()) + 1:02d}"
            small = QFont(option.font)
            small.setFamilies([theme.mono_family()])
            small.setPixelSize(9)
            small.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.0)
            painter.setFont(small)
            painter.setPen(QColor(c["faint"]))
            painter.drawText(
                QRect(rect.left() + 12, rect.top() + 9, 50, 14),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                index_text,
            )

            cover_rect = QRect(
                rect.left() + 12, rect.top() + 28, rect.width() - 24, rect.width() - 24
            )
            pixmap = index.data(Qt.ItemDataRole.DecorationRole)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c["cover"]))
            painter.drawRect(cover_rect)
            if isinstance(pixmap, QPixmap) and not pixmap.isNull():
                scaled = pixmap.scaled(
                    cover_rect.size(),
                    Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                painter.save()
                try:
                    clip = QPainterPath()
                    clip.addRect(QRectF(cover_rect))
                    painter.setClipPath(clip)
                    x = cover_rect.left() + (cover_rect.width() - scaled.width()) // 2
                    y = cover_rect.top() + (cover_rect.height() - scaled.height()) // 2
                    painter.drawPixmap(x, y, scaled)
                finally:
                    painter.restore()
                painter.setPen(QPen(QColor(c["border"]), 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(cover_rect.adjusted(0, 0, -1, -1))

            if hovered or selected:
                overlay = QLinearGradient(
                    cover_rect.left(),
                    cover_rect.top() + cover_rect.height() * 0.6,
                    cover_rect.left(),
                    cover_rect.bottom(),
                )
                overlay.setColorAt(0.0, QColor(0, 0, 0, 0))
                overlay.setColorAt(1.0, QColor(0, 0, 0, 110))
                painter.save()
                try:
                    clip = QPainterPath()
                    clip.addRect(QRectF(cover_rect))
                    painter.setClipPath(clip)
                    painter.fillRect(cover_rect, overlay)
                finally:
                    painter.restore()

                button_size = 36
                bx = cover_rect.right() - button_size - 8
                by = cover_rect.bottom() - button_size - 8
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(QColor(c["accent"]))
                painter.drawRect(QRectF(bx, by, button_size, button_size))
                pen = QPen(QColor(c["accent_text"]), 1.8)
                pen.setCapStyle(Qt.PenCapStyle.SquareCap)
                pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                cx = bx + button_size / 2
                cy = by + button_size / 2
                path = QPainterPath()
                path.moveTo(cx - 5, cy + 1)
                path.lineTo(cx + 5, cy - 5)
                path.moveTo(cx - 1, cy - 5)
                path.lineTo(cx + 5, cy - 5)
                path.lineTo(cx + 5, cy + 1)
                painter.drawPath(path)

            text_x = rect.left() + 12
            text_width = rect.width() - 24
            title_font = QFont(option.font)
            title_font.setPixelSize(14)
            title_font.setWeight(QFont.Weight.DemiBold)
            painter.setFont(title_font)
            painter.setPen(QColor(c["text"]))
            title = QFontMetrics(title_font).elidedText(
                str(index.data(Qt.ItemDataRole.DisplayRole) or ""),
                Qt.TextElideMode.ElideRight,
                text_width,
            )
            y = cover_rect.bottom() + 13
            painter.drawText(QRect(text_x, y, text_width, 18), Qt.AlignmentFlag.AlignLeft, title)

            subtitle = str(index.data(Qt.ItemDataRole.UserRole + 1) or "")
            if subtitle:
                sub_font = QFont(option.font)
                sub_font.setPixelSize(11)
                painter.setFont(sub_font)
                painter.setPen(QColor(c["muted"]))
                painter.drawText(
                    QRect(text_x, y + 20, text_width, 16),
                    Qt.AlignmentFlag.AlignLeft,
                    QFontMetrics(sub_font).elidedText(
                        subtitle, Qt.TextElideMode.ElideRight, text_width
                    ),
                )
            meta = str(index.data(Qt.ItemDataRole.UserRole + 2) or "")
            if meta:
                tiny = QFont(option.font)
                tiny.setFamilies([theme.mono_family()])
                tiny.setPixelSize(8)
                tiny.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.7)
                painter.setFont(tiny)
                painter.setPen(QColor(c["faint"]))
                painter.drawText(
                    QRect(text_x, y + 38, text_width, 14),
                    Qt.AlignmentFlag.AlignLeft,
                    QFontMetrics(tiny).elidedText(meta, Qt.TextElideMode.ElideRight, text_width),
                )
        finally:
            painter.restore()


class ItemsSection(QWidget):
    openRequested = Signal(object)
    downloadRequested = Signal(list)

    def __init__(self, ctx, covers: CoverProvider, section: Section, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.covers = covers
        self.section = section
        self._items = list(section.items)
        self._uri_items: dict[str, list[QListWidgetItem]] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.count_label = QLabel(f"{len(self._items)} шт.", self)
        self.count_label.setObjectName("ToolbarSummary")
        toolbar.addWidget(self.count_label)
        if section.note:
            note = QLabel(section.note, self)
            note.setObjectName("Faint")
            toolbar.addWidget(note)
        toolbar.addStretch(1)
        self.open_button = make_button("Открыть", "external", flat=True, parent=self)
        self.open_button.setAccessibleName("Открыть выбранный элемент")
        self.open_button.setEnabled(False)
        self.open_button.clicked.connect(self._open_selected)
        toolbar.addWidget(self.open_button)
        self.download_button = make_button("Скачать", "download", accent=True, parent=self)
        self.download_button.setAccessibleName("Скачать выбранные элементы")
        self.download_button.setEnabled(False)
        self.download_button.setToolTip("Скачать все треки выбранных альбомов, подкастов и плейлистов")
        self.download_button.clicked.connect(self._download_selected)
        toolbar.addWidget(self.download_button)
        layout.addLayout(toolbar)

        self.list = QListWidget(self)
        self.list.setViewMode(QListView.ViewMode.IconMode)
        self.list.setIconSize(QSize(184, 184))
        self.list.setGridSize(QSize(224, 312))
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setUniformItemSizes(True)
        self.list.setSpacing(2)
        self.list.setMouseTracking(True)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.setItemDelegate(ItemTileDelegate(self.list))
        self.list.setWordWrap(False)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.itemDoubleClicked.connect(self._on_double_click)
        self.list.itemSelectionChanged.connect(self._update_buttons)
        self.list.customContextMenuRequested.connect(self._context_menu)
        layout.addWidget(self.list, 1)

        for idx, item in enumerate(self._items):
            widget_item = QListWidgetItem()
            widget_item.setText(item.title)
            widget_item.setData(ITEM_URI_ROLE, item.cover_uri)
            widget_item.setData(ITEM_INDEX_ROLE, idx)
            widget_item.setData(Qt.ItemDataRole.UserRole + 1, item.subtitle)
            widget_item.setData(Qt.ItemDataRole.UserRole + 2, item.meta)
            widget_item.setData(Qt.ItemDataRole.DecorationRole, covers.pixmap(item.cover_uri, "200x200"))
            tooltip = item.title
            if item.subtitle:
                tooltip += f"\n{item.subtitle}"
            if item.meta:
                tooltip += f"\n{item.meta}"
            widget_item.setToolTip(tooltip)
            self.list.addItem(widget_item)
            if item.cover_uri:
                self._uri_items.setdefault(item.cover_uri, []).append(widget_item)
        self.covers.loaded.connect(self._on_cover_loaded)

    # ------------------------------------------------------------------ events
    def _on_cover_loaded(self, uri: str, size: str) -> None:
        if size != "200x200":
            return
        for item in self._uri_items.get(uri, []):
            item.setData(Qt.ItemDataRole.DecorationRole, self.covers.pixmap(uri, "200x200"))

    def _browse_items(self, selected: Sequence[QListWidgetItem]) -> list[BrowseItem]:
        result = []
        for widget_item in selected:
            idx = widget_item.data(ITEM_INDEX_ROLE)
            if isinstance(idx, int) and 0 <= idx < len(self._items):
                result.append(self._items[idx])
        return result

    def _update_buttons(self) -> None:
        items = self._browse_items(self.list.selectedItems())
        self.open_button.setEnabled(len(items) == 1)
        downloadable = [i for i in items if i.kind in ("album", "podcast", "audiobook", "playlist")]
        self.download_button.setEnabled(bool(downloadable))

    def _on_double_click(self, widget_item: QListWidgetItem) -> None:
        items = self._browse_items([widget_item])
        if items:
            self.openRequested.emit(items[0])

    def _open_selected(self) -> None:
        items = self._browse_items(self.list.selectedItems())
        if items:
            self.openRequested.emit(items[0])

    def _download_selected(self) -> None:
        items = [
            i
            for i in self._browse_items(self.list.selectedItems())
            if i.kind in ("album", "podcast", "audiobook", "playlist")
        ]
        if items:
            self.downloadRequested.emit(items)

    def _context_menu(self, pos) -> None:
        item = self.list.itemAt(pos)
        if item is None:
            return
        items = self._browse_items([item])
        if not items:
            return
        browse = items[0]
        c = theme.current_colors()
        menu = QMenu(self)
        open_action = QAction(icon("external", c["text"], 16), "Открыть", menu)
        open_action.triggered.connect(lambda: self.openRequested.emit(browse))
        menu.addAction(open_action)
        if browse.kind in ("album", "podcast", "audiobook", "playlist"):
            download_action = QAction(
                icon("download", c["text"], 16), f"Скачать «{browse.title}»", menu
            )
            download_action.triggered.connect(lambda: self.downloadRequested.emit([browse]))
            menu.addAction(download_action)
        menu.addSeparator()
        copy_action = QAction(icon("copy", c["text"], 16), "Скопировать название", menu)
        copy_action.triggered.connect(lambda: QGuiApplication.clipboard().setText(browse.title))
        menu.addAction(copy_action)
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def dispose(self) -> None:
        try:
            self.covers.loaded.disconnect(self._on_cover_loaded)
        except (RuntimeError, TypeError):
            pass


class CollectionView(QWidget):
    """Шапка + разделы источника (таблицы треков и карточки)."""

    openItem = Signal(object)
    infoRequested = Signal(object)
    trackSelected = Signal(object)

    def __init__(self, ctx, covers: CoverProvider, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.covers = covers
        self.result: SourceResult | None = None
        self._models: list[TrackTableModel] = []
        self._tables: list[TrackTable] = []
        self._item_sections: list[ItemsSection] = []
        self._tasks: set[asyncio.Task] = set()
        self._actions: list = []
        self._disposed = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.header = QFrame(self)
        self.header.setObjectName("PageHeader")
        self.header.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.header_layout = QHBoxLayout(self.header)
        self.header_layout.setContentsMargins(40, 28, 40, 26)
        self.header_layout.setSpacing(28)
        self.cover = CoverLabel(covers, QSize(176, 176), "400x400", self.header)
        self.cover.setObjectName("HeroCover")
        self.header_layout.addWidget(self.cover, 0, Qt.AlignmentFlag.AlignTop)
        self.header_text = QVBoxLayout()
        self.header_text.setSpacing(6)
        self.kicker_label = QLabel("КОНВЕРТ ИЗ АРХИВА", self.header)
        self.kicker_label.setObjectName("WelcomeEyebrow")
        self.header_text.addWidget(self.kicker_label)
        self.title_label = QLabel(self.header)
        self.title_label.setObjectName("HeroTitle")
        self.title_label.setWordWrap(True)
        self.header_text.addWidget(self.title_label)
        self.subtitle_label = QLabel(self.header)
        self.subtitle_label.setObjectName("HeroSubtitle")
        self.subtitle_label.setWordWrap(True)
        self.header_text.addWidget(self.subtitle_label)
        self.description_label = QLabel(self.header)
        self.description_label.setObjectName("Muted")
        self.description_label.setWordWrap(True)
        self.description_label.setMaximumHeight(66)
        self.description_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.header_text.addWidget(self.description_label)
        self.actions_row = QHBoxLayout()
        self.actions_row.setContentsMargins(0, 10, 0, 0)
        self.actions_row.setSpacing(8)
        self.actions_row.addStretch(1)
        self.header_text.addLayout(self.actions_row)
        self.header_layout.addLayout(self.header_text, 1)
        root.addWidget(self.header)
        root.addWidget(hline(self))

        tabs_holder = QWidget(self)
        tabs_layout = QVBoxLayout(tabs_holder)
        tabs_layout.setContentsMargins(30, 4, 30, 22)
        tabs_layout.setSpacing(0)
        self.tabs = QTabWidget(tabs_holder)
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.setContentsMargins(0, 0, 0, 0)
        tabs_layout.addWidget(self.tabs)
        root.addWidget(tabs_holder, 1)

    # ------------------------------------------------------------------ public
    def set_result(self, result: SourceResult) -> None:
        try:
            self.result = result
            self.kicker_label.setText(
                f"АРХИВ · {result.total_items} ЕДИНИЦ" if result.total_items else "КОНВЕРТ ИЗ АРХИВА"
            )
            self.title_label.setText(result.title)
            self.subtitle_label.setText(result.subtitle)
            self.subtitle_label.setVisible(bool(result.subtitle))
            self.cover.set_cover(result.cover_uri, "400x400")
            self.description_label.setText(result.description or "")
            self.description_label.setVisible(bool(result.description))
            if result.description:
                self.description_label.setToolTip(result.description)
            self._clear_actions()
            for action in result.actions:
                button = make_button(
                    action.label,
                    None,
                    accent=action.primary,
                    flat=not action.primary,
                    tooltip=action.tooltip,
                    parent=self,
                )
                button.clicked.connect(lambda _=False, a=action: self._run_action(a))
                self.actions_row.insertWidget(self.actions_row.count() - 1, button)
                self._actions.append(button)
            if not result.actions:
                self.actions_row.setContentsMargins(0, 0, 0, 0)

            self._dispose_sections()
            while self.tabs.count():
                page = self.tabs.widget(0)
                self.tabs.removeTab(0)
                page.deleteLater()
            sections = [s for s in result.sections if s.tracks or s.items or s.note]
            if not sections:
                empty = EmptyState(
                    "Здесь пока пусто",
                    "В этом разделе нет доступных треков или карточек.",
                    "music",
                    self,
                )
                self.tabs.addTab(empty, "Пусто")
                self.tabs.tabBar().setVisible(False)
                return
            self.tabs.tabBar().setVisible(len(sections) > 1)
            for section in sections:
                try:
                    if section.kind == "tracks":
                        content = self._build_tracks_section(section)
                    else:
                        content = self._build_items_section(section)
                    self.tabs.addTab(content, (section.title or "Раздел").upper())
                except Exception:
                    log.exception("Не удалось построить раздел %s", section.title)
                    raise
        except Exception:
            log.exception("Не удалось показать результат источника")
            raise

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()
        for model in self._models:
            model.dispose()
        self._models.clear()
        for section in self._item_sections:
            section.dispose()
        self._item_sections.clear()

    # ------------------------------------------------------------------ sections
    def _build_tracks_section(self, section: Section) -> QWidget:
        container = QWidget(self)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(0)

        card = QFrame(container)
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(16, 14, 16, 14)
        card_layout.setSpacing(10)
        if section.note:
            note = QLabel(section.note, card)
            note.setObjectName("Faint")
            note.setWordWrap(True)
            card_layout.addWidget(note)

        model = TrackTableModel(self.ctx.queue, self.ctx.cache, self.covers, card)
        model.set_tracks(section.tracks)
        table = TrackTable(card)
        table.set_track_model(model)
        table.downloadRequested.connect(self._queue_tracks)
        table.infoRequested.connect(self.infoRequested)
        table.currentTrackChanged.connect(self.trackSelected)
        self._models.append(model)
        self._tables.append(table)

        toolbar = QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.setSpacing(6)
        summary = QLabel(card)
        summary.setObjectName("ToolbarSummary")
        summary.setText(f"ЗАПИСЕЙ: {len(section.tracks)}")

        def _update_summary(checked: int, total: int) -> None:
            if checked:
                summary.setText(f"ОТМЕЧЕНО {checked} / {total}")
            else:
                summary.setText(f"ЗАПИСЕЙ: {total}")

        model.selectionSummaryChanged.connect(_update_summary)
        toolbar.addWidget(summary)
        toolbar.addStretch(1)
        check_all = make_button(
            "Отметить все", "check", flat=True, tooltip="Отметить все треки раздела", parent=card
        )
        check_all.setAccessibleName("Отметить все треки")
        check_all.clicked.connect(lambda: model.set_all_checked(True))
        uncheck = make_button("Снять", flat=True, tooltip="Снять все отметки", parent=card)
        uncheck.setAccessibleName("Снять все отметки")
        uncheck.clicked.connect(lambda: model.set_all_checked(False))
        toolbar.addWidget(check_all)
        toolbar.addWidget(uncheck)
        download_checked = make_button("Скачать", "download", accent=True, parent=card)
        download_checked.setAccessibleName("Скачать отмеченные треки")
        download_checked.setToolTip(
            "Скачать треки, отмеченные галочками. Если ничего не отмечено — выделенные строки."
        )
        download_checked.clicked.connect(
            lambda: self._queue_tracks(table.tracks_for_download(None), announce_empty=True)
        )
        download_all = make_button("Скачать всё", flat=True, parent=card)
        download_all.setAccessibleName("Скачать все треки раздела")
        download_all.setToolTip("Поставить в очередь все треки этого раздела")
        download_all.clicked.connect(lambda: self._confirm_queue_all(section.tracks))
        toolbar.addWidget(download_checked)
        toolbar.addWidget(download_all)
        card_layout.addLayout(toolbar)
        card_layout.addWidget(table, 1)
        layout.addWidget(card, 1)
        return container

    def _build_items_section(self, section: Section) -> QWidget:
        container = QWidget(self)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 14, 0, 0)
        layout.setSpacing(0)

        card = QFrame(container)
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(18, 16, 18, 14)
        card_layout.setSpacing(0)
        items = ItemsSection(self.ctx, self.covers, section, card)
        items.openRequested.connect(self.openItem)
        items.downloadRequested.connect(self._download_items)
        self._item_sections.append(items)
        card_layout.addWidget(items, 1)
        layout.addWidget(card, 1)
        return container

    def _dispose_sections(self) -> None:
        for model in self._models:
            model.dispose()
        self._models.clear()
        for section in self._item_sections:
            section.dispose()
        self._item_sections.clear()
        self._tables.clear()

    def _clear_actions(self) -> None:
        self._actions.clear()
        while self.actions_row.count() > 1:
            item = self.actions_row.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()

    # ------------------------------------------------------------------ actions
    def _run_action(self, action) -> None:
        try:
            result = action.callback()
            if asyncio.iscoroutine(result):
                task = asyncio.ensure_future(self._await_action(result))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
        except UserError as exc:
            self.ctx.notify(exc.message, "error")
        except Exception as exc:
            log.exception("Ошибка действия страницы")
            self.ctx.notify(f"Не удалось выполнить действие: {exc}", "error")

    async def _await_action(self, coro) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except UserError as exc:
            self.ctx.notify(exc.message, "error")
        except Exception as exc:
            log.exception("Ошибка действия страницы")
            self.ctx.notify("Не удалось выполнить действие. Подробности в логе.", "error")

    def _confirm_queue_all(self, tracks: Sequence[TrackData]) -> None:
        if len(tracks) > 200:
            answer = QMessageBox.question(
                self,
                "Скачать всё",
                f"Поставить в очередь {len(tracks)} {tracks_word(len(tracks))}?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self._queue_tracks(tracks)

    def _queue_tracks(self, tracks: Sequence[TrackData], announce_empty: bool = False) -> None:
        tracks = [t for t in tracks if t is not None]
        if not tracks:
            if announce_empty:
                self.ctx.notify(
                    "Отметьте треки галочками или выделите строки в таблице.", "warning"
                )
            return
        available = [t for t in tracks if t.available]
        skipped = len(tracks) - len(available)
        added = self.ctx.queue.add_tracks(available)
        parts = [f"В очередь добавлено: {added}"]
        if added < len(available):
            parts.append(f"уже были в очереди: {len(available) - added}")
        if skipped:
            parts.append(f"недоступны: {skipped}")
        level = "success" if added else "info"
        self.ctx.notify(" · ".join(parts), level)
        if added and len(available) >= 5:
            self.ctx.notify("Загрузки идут в фоне — прогресс внизу окна.", "info")

    def _download_items(self, items: Sequence[BrowseItem]) -> None:
        if not items:
            return
        if len(items) > 4:
            answer = QMessageBox.question(
                self,
                "Скачать выбранные",
                f"Загрузить треки из {len(items)} элементов и поставить их в очередь?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.Yes,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        task = asyncio.ensure_future(self._download_items_async(items))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _download_items_async(self, items: Sequence[BrowseItem]) -> None:
        self.ctx.notify(f"Загружаю треки: {len(items)} элемент(ов)…", "info")
        semaphore = asyncio.Semaphore(3)
        total_added = 0
        failed = 0

        async def load(item: BrowseItem) -> int:
            nonlocal failed
            async with semaphore:
                if self._disposed:
                    return 0
                try:
                    source = None
                    if item.kind in ("album", "podcast", "audiobook"):
                        source = AlbumSource(self.ctx, item.id, item.title)
                    elif item.kind == "playlist":
                        uid = item.payload.get("uid")
                        kind = item.payload.get("kind")
                        if uid is None or kind is None:
                            parts = item.id.split(":", 1)
                            uid, kind = (parts + [None])[:2]
                        source = PlaylistSource(self.ctx, uid, kind, item.title)
                    if source is None:
                        return 0
                    result = await source.load()
                    if self._disposed:
                        return 0
                    tracks = [t for t in result.tracks if t.available]
                    return self.ctx.queue.add_tracks(tracks)
                except UserError as exc:
                    failed += 1
                    self.ctx.notify(f"«{item.title}»: {exc.message}", "warning")
                    return 0
                except Exception as exc:
                    failed += 1
                    log.exception("Не удалось загрузить элемент %s", item.title)
                    self.ctx.notify(f"«{item.title}»: не удалось загрузить треки.", "warning")
                    return 0

        results = await asyncio.gather(*(load(i) for i in items))
        total_added = sum(results)
        text = f"В очередь добавлено {total_added} {tracks_word(total_added)}"
        if failed:
            text += f", ошибок: {failed}"
        self.ctx.notify(text, "success" if total_added else "warning")

    def set_sort(self, column: int, descending: bool = False) -> None:
        for table in self._tables:
            table.sortByColumn(
                column, Qt.SortOrder.DescendingOrder if descending else Qt.SortOrder.AscendingOrder
            )

    def tables(self) -> list[TrackTable]:
        return self._tables
