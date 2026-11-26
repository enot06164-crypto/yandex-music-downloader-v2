"""Страница очереди: таблица задач, управление, прогресс."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from ..models import format_size
from ..queue import QueueEvent, QueueTask, TaskStatus
from . import theme
from .icons import icon
from .track_model import short_quality
from .widgets import EmptyState, ProgressDelegate, hline, make_button, open_path

log = logging.getLogger(__name__)

HEADERS = ("#", "Статус", "Исполнитель", "Название", "Альбом", "Качество", "Прогресс", "Размер", "Примечание")
COL_NUM = 0
COL_STATUS = 1
COL_ARTIST = 2
COL_TITLE = 3
COL_ALBUM = 4
COL_QUALITY = 5
COL_PROGRESS = 6
COL_SIZE = 7
COL_NOTE = 8

TASK_ROLE = Qt.ItemDataRole.UserRole + 21


class QueueModel(QAbstractTableModel):
    def __init__(self, queue, parent=None):
        super().__init__(parent)
        self.queue = queue
        self._tasks: list[QueueTask] = []
        self._rows: dict[str, int] = {}
        self._filter = "all"
        self._disposed = False
        self.queue.add_listener(self._on_queue_event)
        self.rebuild()

    # ------------------------------------------------------------------ filter
    def set_filter(self, key: str) -> None:
        if key == self._filter:
            return
        self._filter = key
        self.rebuild()

    def _matches(self, task: QueueTask) -> bool:
        if self._filter == "all":
            return True
        if self._filter == "active":
            return task.status.is_active
        if self._filter == "errors":
            return task.status in (TaskStatus.ERROR, TaskStatus.UNAVAILABLE)
        if self._filter == "finished":
            return task.status.is_finished and task.status != TaskStatus.ERROR
        return True

    def rebuild(self) -> None:
        self.beginResetModel()
        self._tasks = [t for t in self.queue.tasks if self._matches(t)]
        self._rows = {t.track_id: i for i, t in enumerate(self._tasks)}
        self.endResetModel()

    # ------------------------------------------------------------------ Qt API
    def rowCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self._tasks)

    def columnCount(self, parent=QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section: int, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return HEADERS[section] if 0 <= section < len(HEADERS) else ""
            if role == Qt.ItemDataRole.TextAlignmentRole:
                return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return None

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        return (
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
        )

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        if row < 0 or row >= len(self._tasks):
            return None
        task = self._tasks[row]
        track = task.track
        column = index.column()
        colors = theme.current_colors()

        if role == TASK_ROLE:
            return task
        if role == Qt.ItemDataRole.DisplayRole:
            if column == COL_NUM:
                return str(row + 1)
            if column == COL_STATUS:
                return task.status.label
            if column == COL_ARTIST:
                return track.artists or "Неизвестный исполнитель"
            if column == COL_TITLE:
                return track.title
            if column == COL_ALBUM:
                return track.album or "—"
            if column == COL_QUALITY:
                return short_quality(task.quality) if task.quality else "—"
            if column == COL_PROGRESS:
                if task.status == TaskStatus.DONE:
                    return "100%"
                if task.status == TaskStatus.SKIPPED:
                    return "готово"
                return f"{task.percent:.0f}%" if task.total else "—"
            if column == COL_SIZE:
                size = task.size or task.total
                if size:
                    return format_size(size)
                return "—"
            if column == COL_NOTE:
                if task.error:
                    return task.error
                if task.note:
                    return task.note
                if task.path:
                    return str(task.path)
                return ""
            return ""
        if role == Qt.ItemDataRole.UserRole and column == COL_PROGRESS:
            if task.status == TaskStatus.DONE:
                return 100.0
            if task.status == TaskStatus.SKIPPED:
                return 100.0
            return task.percent
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if column in (COL_NUM, COL_PROGRESS, COL_SIZE):
                return int(Qt.AlignmentFlag.AlignCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.ForegroundRole:
            if column == COL_STATUS:
                return QColor(self._status_color(task))
            if column == COL_NOTE and task.error:
                return QColor(colors["danger"])
            if column == COL_ARTIST:
                return QColor(colors["muted"])
            if column == COL_SIZE:
                return QColor(colors["muted"])
            return None
        if role == Qt.ItemDataRole.ToolTipRole:
            lines = [f"{track.artists} — {track.title}"]
            if task.status.value == "downloading" and task.total:
                lines.append(
                    f"{task.percent:.1f}% · {format_size(task.progress)} из {format_size(task.total)} · {task.speed_text}"
                )
            if task.error:
                lines.append(f"Ошибка: {task.error}")
            if task.note:
                lines.append(task.note)
            if task.path:
                lines.append(str(task.path))
            return "\n".join(lines)
        return None

    @staticmethod
    def _status_color(task: QueueTask) -> str:
        colors = theme.current_colors()
        return {
            TaskStatus.DONE: colors["success"],
            TaskStatus.SKIPPED: colors["muted"],
            TaskStatus.ERROR: colors["danger"],
            TaskStatus.UNAVAILABLE: colors["faint"],
            TaskStatus.CANCELLED: colors["faint"],
            TaskStatus.DOWNLOADING: colors["accent"],
            TaskStatus.WAITING: colors["warning"],
            TaskStatus.PAUSED: colors["warning"],
        }.get(task.status, colors["text"])

    def task_at(self, row: int) -> QueueTask | None:
        if 0 <= row < len(self._tasks):
            return self._tasks[row]
        return None

    # ------------------------------------------------------------------ events
    def _on_queue_event(self, event: QueueEvent, task: QueueTask | None) -> None:
        if self._disposed:
            return
        if event == QueueEvent.TASK_ADDED and task is not None:
            self._insert(task)
        elif event == QueueEvent.TASK_REMOVED and task is not None:
            self._remove(task)
        elif event == QueueEvent.TASK_UPDATED and task is not None:
            self._update(task)
        elif event in (QueueEvent.PAUSED_ALL, QueueEvent.RESUMED_ALL):
            if self._tasks:
                top = self.index(0, 0)
                bottom = self.index(len(self._tasks) - 1, len(HEADERS) - 1)
                self.dataChanged.emit(top, bottom)

    def _insert(self, task: QueueTask) -> None:
        if not self._matches(task) or task.track_id in self._rows:
            return
        row = len(self._tasks)
        self.beginInsertRows(QModelIndex(), row, row)
        self._tasks.append(task)
        self._rows[task.track_id] = row
        self.endInsertRows()

    def _remove(self, task: QueueTask) -> None:
        row = self._rows.pop(task.track_id, None)
        if row is None:
            return
        self.beginRemoveRows(QModelIndex(), row, row)
        self._tasks.pop(row)
        self.endRemoveRows()
        for i in range(row, len(self._tasks)):
            self._rows[self._tasks[i].track_id] = i

    def _update(self, task: QueueTask) -> None:
        row = self._rows.get(task.track_id)
        matches = self._matches(task)
        if row is None:
            if matches:
                self._insert(task)
            return
        if not matches:
            self._remove(task)
            return
        self.dataChanged.emit(
            self.index(row, 0),
            self.index(row, len(HEADERS) - 1),
            [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ForegroundRole, Qt.ItemDataRole.ToolTipRole],
        )
        if self._filter == "active":
            # Прогресс обновляется часто — перерисовываем только строку.
            pass

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self.queue.remove_listener(self._on_queue_event)


class QueuePage(QWidget):
    infoRequested = Signal(object)
    pauseAllRequested = Signal()
    resumeAllRequested = Signal()

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        layout = QVBoxLayout(self)
        layout.setContentsMargins(40, 26, 40, 18)
        layout.setSpacing(12)
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(3)
        eyebrow = QLabel("08  /  ОЧЕРЕДЬ", self)
        eyebrow.setObjectName("WelcomeEyebrow")
        title_box.addWidget(eyebrow)
        title = QLabel("Очередь загрузок", self)
        title.setObjectName("PageTitle")
        title_box.addWidget(title)
        self.subtitle = QLabel("", self)
        self.subtitle.setObjectName("PageSubtitle")
        title_box.addWidget(self.subtitle)
        header.addLayout(title_box)
        header.addStretch(1)
        layout.addLayout(header)

        stats_row = QHBoxLayout()
        stats_row.setSpacing(0)
        self.stat_total = self._stat_block(stats_row, "ВСЕГО")
        self.stat_active = self._stat_block(stats_row, "В РАБОТЕ")
        self.stat_done = self._stat_block(stats_row, "ГОТОВО")
        self.stat_error = self._stat_block(stats_row, "ОШИБКИ")
        layout.addLayout(stats_row)
        layout.addWidget(hline(self))

        toolbar = QHBoxLayout()
        toolbar.setSpacing(8)
        self.filter_combo = QComboBox(self)
        self.filter_combo.addItem("Все задачи", "all")
        self.filter_combo.addItem("Активные", "active")
        self.filter_combo.addItem("Ошибки", "errors")
        self.filter_combo.addItem("Завершённые", "finished")
        self.filter_combo.currentIndexChanged.connect(
            lambda: self.model.set_filter(self.filter_combo.currentData())
        )
        self.filter_combo.setAccessibleName("Фильтр очереди")
        toolbar.addWidget(self.filter_combo)
        toolbar.addStretch(1)
        # Подписанные кнопки вместо безымянных иконок: действие видно
        # без наведения курсора. Минимальная ширина 1px — иначе текст кнопок
        # раздувает минимальный размер страницы и узкое окно перестаёт
        # скрывать второстепенные колонки таблицы.
        self.pause_button = make_button(
            "Пауза", "pause", flat=True, tooltip="Приостановить все загрузки", parent=self
        )
        self.pause_button.setMinimumWidth(1)
        self.pause_button.setAccessibleName("Пауза всех загрузок")
        self.pause_button.clicked.connect(self._toggle_pause)
        toolbar.addWidget(self.pause_button)
        self.cancel_all_button = make_button(
            "Отменить все", "cancel", flat=True, danger=True,
            tooltip="Отменить все активные загрузки", parent=self,
        )
        self.cancel_all_button.setMinimumWidth(1)
        self.cancel_all_button.setAccessibleName("Отменить все загрузки")
        self.cancel_all_button.clicked.connect(self._cancel_all)
        toolbar.addWidget(self.cancel_all_button)
        self.retry_button = make_button(
            "Повторить ошибки", "retry", flat=True,
            tooltip="Поставить задачи с ошибками обратно в очередь", parent=self,
        )
        self.retry_button.setMinimumWidth(1)
        self.retry_button.setAccessibleName("Повторить ошибки")
        self.retry_button.clicked.connect(self._retry_failed)
        toolbar.addWidget(self.retry_button)
        self.clear_button = make_button(
            "Убрать готовые", "trash", flat=True,
            tooltip="Убрать завершённые задачи из списка", parent=self,
        )
        self.clear_button.setMinimumWidth(1)
        self.clear_button.setAccessibleName("Убрать завершённые задачи")
        self.clear_button.clicked.connect(self._clear_finished)
        toolbar.addWidget(self.clear_button)
        self.folder_button = make_button(
            "Папка", "folder", flat=True, tooltip="Открыть папку загрузок", parent=self
        )
        self.folder_button.setMinimumWidth(1)
        self.folder_button.setAccessibleName("Открыть папку загрузок")
        self.folder_button.clicked.connect(self._open_download_folder)
        toolbar.addWidget(self.folder_button)
        layout.addLayout(toolbar)

        self.table = QTableView(self)
        self.table.setAccessibleName("Таблица очереди загрузок")
        self.model = QueueModel(ctx.queue, self.table)
        self.table.setModel(self.model)
        self.table.setShowGrid(False)
        self.table.setWordWrap(False)
        self.table.setAlternatingRowColors(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setIconSize(QSize(32, 32))
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._context_menu)
        self.table.doubleClicked.connect(self._open_task)
        vertical = self.table.verticalHeader()
        vertical.setVisible(False)
        vertical.setDefaultSectionSize(48)
        vertical.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header_view = self.table.horizontalHeader()
        header_view.setHighlightSections(False)
        header_view.setSectionsClickable(False)
        header_view.setFixedHeight(38)
        header_view.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        header_view.setSectionResizeMode(COL_ARTIST, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(COL_TITLE, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(COL_ALBUM, QHeaderView.ResizeMode.Stretch)
        header_view.setSectionResizeMode(COL_NOTE, QHeaderView.ResizeMode.Stretch)
        header_view.setStretchLastSection(True)
        self.table.setColumnWidth(COL_NUM, 38)
        self.table.setColumnWidth(COL_STATUS, 108)
        self.table.setColumnWidth(COL_QUALITY, 84)
        self.table.setColumnWidth(COL_PROGRESS, 120)
        self.table.setColumnWidth(COL_SIZE, 88)
        self.table.setItemDelegateForColumn(COL_PROGRESS, ProgressDelegate(self.table))
        self.table_card = QFrame(self)
        self.table_card.setObjectName("Card")
        table_layout = QVBoxLayout(self.table_card)
        table_layout.setContentsMargins(16, 12, 16, 14)
        table_layout.setSpacing(0)
        table_layout.addWidget(self.table)
        layout.addWidget(self.table_card, 1)

        self.empty = EmptyState(
            "Очередь пуста",
            "Отметьте треки на любой странице и нажмите «Скачать» — задачи появятся здесь.",
            "queue",
            self,
        )
        self.empty.hide()
        layout.addWidget(self.empty, 1)

        self.ctx.queue.add_listener(self._on_queue_event)
        self._update_header()
        self._update_empty()

    # ------------------------------------------------------------------ state
    def _stat_block(self, row: QHBoxLayout, label_text: str) -> QLabel:
        block = QFrame(self)
        block.setObjectName("StatBlock")
        block_layout = QVBoxLayout(block)
        block_layout.setContentsMargins(0, 8, 28, 10)
        block_layout.setSpacing(0)
        value = QLabel("0", block)
        value.setObjectName("StatValue")
        block_layout.addWidget(value)
        label = QLabel(label_text, block)
        label.setObjectName("StatLabel")
        block_layout.addWidget(label)
        row.addWidget(block)
        return value

    def _on_queue_event(self, event: QueueEvent, task: QueueTask | None) -> None:
        if event == QueueEvent.STATS or event in (
            QueueEvent.TASK_ADDED,
            QueueEvent.TASK_REMOVED,
            QueueEvent.TASK_UPDATED,
            QueueEvent.PAUSED_ALL,
            QueueEvent.RESUMED_ALL,
        ):
            self._update_header()
            self._update_empty()

    def _update_header(self) -> None:
        stats = self.ctx.queue.stats()
        parts = []
        if stats.downloading:
            parts.append(f"СКАЧИВАЕТСЯ {stats.downloading}")
        if stats.waiting:
            parts.append(f"ОЖИДАЕТ {stats.waiting}")
        if stats.paused:
            parts.append(f"ПАУЗА {stats.paused}")
        if stats.speed:
            parts.append(stats.speed_text)
        self.subtitle.setText("  /  ".join(parts) if parts else "Здесь появятся ваши загрузки")
        self.stat_total.setText(str(stats.total))
        self.stat_active.setText(str(stats.waiting + stats.downloading + stats.paused))
        self.stat_done.setText(str(stats.done + stats.skipped + stats.unavailable))
        self.stat_error.setText(str(stats.error))
        paused_all = self.ctx.queue.is_paused_all()
        self.pause_button.setToolTip(
            "Продолжить все загрузки" if paused_all else "Приостановить все загрузки"
        )
        self.pause_button.setIcon(
            icon("play" if paused_all else "pause", theme.current_colors()["muted"], 15)
        )
        active = stats.waiting + stats.downloading + stats.paused
        self.pause_button.setEnabled(bool(active))
        self.cancel_all_button.setEnabled(bool(active))
        self.retry_button.setEnabled(bool(stats.error or stats.cancelled))
        self.clear_button.setEnabled(bool(stats.done or stats.skipped or stats.unavailable or stats.error or stats.cancelled))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # Считаем по ширине страницы: viewport таблицы на момент resize ещё
        # не разложен и равен минимальной ширине, из-за чего колонки навсегда
        # скрывались даже в широком окне.
        width = max(0, self.width() - 70)
        self.table.setColumnHidden(COL_ALBUM, width < 760)
        self.table.setColumnHidden(COL_QUALITY, width < 700)
        self.table.setColumnHidden(COL_SIZE, width < 640)
        self.table.setColumnHidden(COL_NOTE, width < 560)

    def _update_empty(self) -> None:
        empty = self.ctx.queue.task_count() == 0
        self.table.setVisible(not empty)
        self.table_card.setVisible(not empty)
        self.empty.setVisible(empty)

    # ------------------------------------------------------------------ actions
    def _toggle_pause(self) -> None:
        if self.ctx.queue.is_paused_all():
            self.ctx.queue.resume_all()
        else:
            self.ctx.queue.pause_all()

    def _cancel_all(self) -> None:
        active = [t for t in self.ctx.queue.tasks if t.status.is_active]
        if not active:
            return
        answer = QMessageBox.question(
            self,
            "Отменить загрузки",
            f"Отменить {len(active)} активных задач? Незавершённые файлы будут удалены.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.ctx.queue.cancel_all()

    def _retry_failed(self) -> None:
        count = self.ctx.queue.retry_failed()
        self.ctx.notify(f"Повторно поставлено задач: {count}", "info" if count else "warning")

    def _clear_finished(self) -> None:
        removed = self.ctx.queue.clear_finished()
        if removed:
            self.ctx.notify(f"Удалено завершённых задач: {removed}", "info")

    def _open_download_folder(self) -> None:
        path = Path(self.ctx.config.download_dir).expanduser()
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.ctx.notify(f"Не удалось открыть папку: {exc}", "error")
            return
        if not open_path(path):
            self.ctx.notify("Не удалось открыть папку в проводнике.", "error")

    def _selected_tasks(self) -> list[QueueTask]:
        rows = sorted({i.row() for i in self.table.selectionModel().selectedRows()})
        return [t for t in (self.model.task_at(r) for r in rows) if t is not None]

    def _open_task(self, index: QModelIndex) -> None:
        task = self.model.task_at(index.row())
        if task is None:
            return
        if task.path and Path(task.path).exists():
            open_path(Path(task.path))
        else:
            self.infoRequested.emit(task.track)

    def _context_menu(self, pos) -> None:
        index = self.table.indexAt(pos)
        if not index.isValid():
            return
        task = self.model.task_at(index.row())
        if task is None:
            return
        selected = self._selected_tasks()
        tasks = selected if task in selected else [task]
        c = theme.current_colors()
        menu = QMenu(self)
        queue = self.ctx.queue

        def act(label: str, icon_name: str, callback, enabled: bool = True, color: str | None = None) -> None:
            action = QAction(icon(icon_name, color or c["text"], 16), label, menu)
            action.setEnabled(enabled)
            action.triggered.connect(callback)
            menu.addAction(action)

        if len(tasks) == 1:
            only = tasks[0]
            if only.status == TaskStatus.DOWNLOADING:
                act("Пауза", "pause", lambda: queue.pause_task(only.track_id))
                act("Отменить", "cancel", lambda: queue.cancel_task(only.track_id), color=c["danger"])
            elif only.status == TaskStatus.PAUSED:
                act("Продолжить", "play", lambda: queue.resume_task(only.track_id))
                act("Отменить", "cancel", lambda: queue.cancel_task(only.track_id), color=c["danger"])
            elif only.status == TaskStatus.WAITING:
                act("Убрать из очереди", "trash", lambda: queue.remove_task(only.track_id))
                act("Отменить", "cancel", lambda: queue.cancel_task(only.track_id))
            else:
                act("Скачать снова", "retry", lambda: queue.retry_task(only.track_id, force=True))
                act("Убрать из очереди", "trash", lambda: queue.remove_task(only.track_id))
            if only.path and Path(only.path).exists():
                act("Открыть папку с файлом", "folder", lambda: open_path(Path(only.path)))
            act("Информация о треке", "info", lambda: self.infoRequested.emit(only.track))
            menu.addSeparator()
        else:
            active = [t for t in tasks if t.status.is_active]
            act(
                f"Поставить на паузу ({len(active)})" if active else "Поставить на паузу",
                "pause",
                lambda: [queue.pause_task(t.track_id) for t in tasks],
                enabled=bool(active),
            )
            act(
                "Продолжить выбранные",
                "play",
                lambda: [queue.resume_task(t.track_id) for t in tasks],
                enabled=any(t.status == TaskStatus.PAUSED for t in tasks),
            )
            act(
                "Отменить выбранные",
                "cancel",
                lambda: [queue.cancel_task(t.track_id) for t in tasks],
                enabled=bool(active),
                color=c["danger"],
            )
            act(
                "Убрать из очереди",
                "trash",
                lambda: [queue.remove_task(t.track_id) for t in tasks],
            )
            menu.addSeparator()

        act(
            "Скопировать название",
            "copy",
            lambda: QGuiApplication.clipboard().setText(
                "\n".join(f"{t.track.artists} — {t.track.title}" for t in tasks)
            ),
        )
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def dispose(self) -> None:
        self.ctx.queue.remove_listener(self._on_queue_event)
        self.model.dispose()
