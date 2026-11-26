"""Таблица треков: сортировка, контекстное меню, выбор для скачивания."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QModelIndex, QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QAction,
    QGuiApplication,
    QKeyEvent,
    QPainter,
    QPainterPath,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QMenu,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
)

from ..models import TrackData, tracks_word
from ..queue import TaskStatus
from . import theme
from .icons import icon
from .track_model import (
    COL_ALBUM,
    COL_ARTIST,
    COL_CHECK,
    COL_COVER,
    COL_DURATION,
    COL_QUALITY,
    COL_STATUS,
    COL_TITLE,
    TRACK_ROLE,
    TrackProxyModel,
    TrackTableModel,
)
from .widgets import open_path


class CoverDelegate(QStyledItemDelegate):
    """Небольшая скруглённая обложка по центру ячейки.

    QStyledItemDelegate берёт размер QPixmap как есть и игнорирует iconSize,
    поэтому обложку рисуем сами: вписываем её в квадрат ``size`` с полями.
    """

    def __init__(self, size: int = 38, radius: int = 6, parent=None):
        super().__init__(parent)
        self._size = size
        self._radius = radius

    def paint(self, painter: QPainter, option, index: QModelIndex) -> None:
        # Фон, выделение и т.п. рисует штатный делегат, но без своей иконки.
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.features &= ~QStyleOptionViewItem.ViewItemFeature.HasDecoration
        widget = opt.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, widget)

        pixmap = index.data(Qt.ItemDataRole.DecorationRole)
        if not isinstance(pixmap, QPixmap) or pixmap.isNull():
            return
        side = min(self._size, option.rect.width(), option.rect.height())
        if side <= 0:
            return
        target = QRectF(
            option.rect.center().x() - side / 2 + 0.5,
            option.rect.center().y() - side / 2 + 0.5,
            side,
            side,
        )
        dpr = painter.device().devicePixelRatioF() or 1.0
        scaled = pixmap.scaled(
            QSize(round(side * dpr), round(side * dpr)),
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        scaled.setDevicePixelRatio(dpr)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(target, self._radius, self._radius)
        painter.setClipPath(clip)
        # QPixmap с devicePixelRatio рисуется в логических пикселях.
        x = target.center().x() - scaled.width() / dpr / 2
        y = target.center().y() - scaled.height() / dpr / 2
        painter.drawPixmap(QPointF(x, y), scaled)
        painter.restore()


class TrackTable(QTableView):
    currentTrackChanged = Signal(object)
    downloadRequested = Signal(list)
    infoRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.track_model: TrackTableModel | None = None
        self.proxy = TrackProxyModel(self)
        self.setModel(self.proxy)
        self.setSortingEnabled(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setAlternatingRowColors(False)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setIconSize(QSize(38, 38))
        self.setItemDelegateForColumn(COL_COVER, CoverDelegate(38, radius=6, parent=self))
        self.setAccessibleName("Таблица треков")
        self.setMouseTracking(True)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self.doubleClicked.connect(self._on_double_click)
        self.selectionModel().currentRowChanged.connect(self._on_current_changed)

        vertical = self.verticalHeader()
        vertical.setVisible(False)
        vertical.setDefaultSectionSize(48)
        vertical.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        vertical.setMinimumSectionSize(48)

        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.setFixedHeight(34)
        self._configure_columns()
        self.setMinimumHeight(220)

    def _configure_columns(self) -> None:
        """Ширины и режимы колонок.

        QHeaderView сбрасывает секции при смене source-модели прокси, поэтому
        вызывать это нужно после ``proxy.setSourceModel()`` (иначе все колонки
        становятся по 100 px и таблица не заполняет окно).
        """
        header = self.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        self.setColumnWidth(COL_CHECK, 34)
        self.setColumnWidth(COL_COVER, 50)
        self.setColumnWidth(COL_ARTIST, 152)
        self.setColumnWidth(COL_ALBUM, 152)
        self.setColumnWidth(COL_DURATION, 62)
        self.setColumnWidth(COL_QUALITY, 96)
        self.setColumnWidth(COL_STATUS, 118)
        header.setSectionResizeMode(COL_ARTIST, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(COL_TITLE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(COL_ALBUM, QHeaderView.ResizeMode.Interactive)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        width = self.viewport().width()
        self.setColumnHidden(COL_ALBUM, width < 760)
        self.setColumnHidden(COL_QUALITY, width < 600)
        self.setColumnHidden(COL_STATUS, width < 540)

    # ------------------------------------------------------------------ model
    def set_track_model(self, model: TrackTableModel) -> None:
        self.track_model = model
        self.proxy.setSourceModel(model)
        model.selectionSummaryChanged.connect(self._on_summary)
        self.setSortingEnabled(True)
        self.sortByColumn(-1, Qt.SortOrder.AscendingOrder)
        header = self.horizontalHeader()
        header.setSortIndicatorShown(False)
        # setSourceModel() сбрасывает секции заголовка — настраиваем их заново.
        self._configure_columns()

    def _on_summary(self, checked: int, total: int) -> None:
        self.viewport().update()

    # ------------------------------------------------------------------ selection
    def _on_current_changed(self, current: QModelIndex, previous: QModelIndex) -> None:
        if not current.isValid():
            return
        source = self.proxy.mapToSource(current)
        track = self._track_at_source(source.row())
        if track is not None:
            self.currentTrackChanged.emit(track)

    def _on_double_click(self, index: QModelIndex) -> None:
        source = self.proxy.mapToSource(index)
        track = self._track_at_source(source.row())
        if track is not None:
            self.infoRequested.emit(track)

    def _track_at_source(self, row: int) -> TrackData | None:
        if self.track_model is None:
            return None
        return self.track_model.track(row)

    def selected_tracks(self) -> list[TrackData]:
        if self.track_model is None:
            return []
        rows = sorted({self.proxy.mapToSource(i).row() for i in self.selectionModel().selectedRows()})
        return [t for t in (self.track_model.track(r) for r in rows) if t is not None]

    def tracks_for_download(self, clicked_row: int | None = None) -> list[TrackData]:
        """Отмеченные; если ничего не отмечено — выделенные; иначе — строка под курсором."""
        if self.track_model is None:
            return []
        checked = self.track_model.checked_tracks()
        if checked:
            return checked
        selected = self.selected_tracks()
        if selected:
            return selected
        if clicked_row is not None:
            track = self._track_at_source(clicked_row)
            if track is not None:
                return [track]
        return []

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            indexes = self.selectionModel().selectedRows()
            if indexes:
                track = self._track_at_source(self.proxy.mapToSource(indexes[0]).row())
                if track is not None:
                    self.infoRequested.emit(track)
                    return
        if event.key() == Qt.Key.Key_A and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.selectAll()
            return
        super().keyPressEvent(event)

    # ------------------------------------------------------------------ context
    def _show_context_menu(self, pos: QPoint) -> None:
        if self.track_model is None:
            return
        index = self.indexAt(pos)
        clicked_row = self.proxy.mapToSource(index).row() if index.isValid() else None
        clicked_track = self._track_at_source(clicked_row) if clicked_row is not None else None
        tracks = self.tracks_for_download(clicked_row)
        if not tracks and clicked_track is None:
            return
        c = theme.current_colors()
        menu = QMenu(self)

        if tracks:
            count = len(tracks)
            title = tracks[0].title if count == 1 else f"{count} {tracks_word(count)}"
            action = QAction(icon("download", c["text"], 16), f"Скачать «{title}»", menu)
            action.triggered.connect(lambda: self.downloadRequested.emit(tracks))
            menu.addAction(action)
        if clicked_track is not None:
            info = QAction(icon("info", c["text"], 16), "Информация о треке", menu)
            info.triggered.connect(lambda: self.infoRequested.emit(clicked_track))
            menu.addAction(info)

        task = self.track_model.queue.get(clicked_track.id) if clicked_track else None
        if task is not None:
            menu.addSeparator()
            queue = self.track_model.queue
            if task.status == TaskStatus.DOWNLOADING:
                pause = QAction(icon("pause", c["text"], 16), "Пауза", menu)
                pause.triggered.connect(lambda: queue.pause_task(task.track_id))
                menu.addAction(pause)
                cancel = QAction(icon("cancel", c["danger"], 16), "Отменить загрузку", menu)
                cancel.triggered.connect(lambda: queue.cancel_task(task.track_id))
                menu.addAction(cancel)
            elif task.status == TaskStatus.PAUSED:
                resume = QAction(icon("play", c["text"], 16), "Продолжить", menu)
                resume.triggered.connect(lambda: queue.resume_task(task.track_id))
                menu.addAction(resume)
                cancel = QAction(icon("cancel", c["danger"], 16), "Отменить загрузку", menu)
                cancel.triggered.connect(lambda: queue.cancel_task(task.track_id))
                menu.addAction(cancel)
            elif task.status.is_finished:
                retry = QAction(icon("retry", c["text"], 16), "Скачать снова", menu)
                retry.triggered.connect(lambda: queue.retry_task(task.track_id, force=True))
                menu.addAction(retry)
                remove = QAction(icon("trash", c["text"], 16), "Убрать из очереди", menu)
                remove.triggered.connect(lambda: queue.remove_task(task.track_id))
                menu.addAction(remove)
            else:
                cancel = QAction(icon("cancel", c["text"], 16), "Убрать из очереди", menu)
                cancel.triggered.connect(lambda: queue.remove_task(task.track_id))
                menu.addAction(cancel)

            path = Path(task.path) if isinstance(task.path, str) and task.path else None
            if path is not None and path.exists():
                open_folder = QAction(icon("folder", c["text"], 16), "Открыть папку с файлом", menu)
                open_folder.triggered.connect(lambda: open_path(path))
                menu.addAction(open_folder)

        if clicked_track is not None:
            menu.addSeparator()
            copy_title = QAction(icon("copy", c["text"], 16), "Скопировать название", menu)
            copy_title.triggered.connect(
                lambda: QGuiApplication.clipboard().setText(
                    f"{clicked_track.artists} — {clicked_track.title}"
                )
            )
            menu.addAction(copy_title)
            copy_isrc = QAction(icon("copy", c["text"], 16), "Скопировать ISRC", menu)
            copy_isrc.setEnabled(bool(clicked_track.isrc))
            copy_isrc.triggered.connect(
                lambda: QGuiApplication.clipboard().setText(clicked_track.isrc)
            )
            menu.addAction(copy_isrc)
        menu.exec(self.viewport().mapToGlobal(pos))
