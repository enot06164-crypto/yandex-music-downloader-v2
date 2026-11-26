"""Модель таблицы треков с галочками, сортировкой и статусами загрузки."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Sequence

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QFont

from ..models import TrackData
from ..queue import QueueEvent, QueueTask, TaskStatus
from . import theme
from .covers import CoverProvider

log = logging.getLogger(__name__)

COL_CHECK = 0
COL_COVER = 1
COL_ARTIST = 2
COL_TITLE = 3
COL_ALBUM = 4
COL_DURATION = 5
COL_QUALITY = 6
COL_STATUS = 7

HEADERS = ("", "", "Исполнитель", "Название", "Альбом", "Время", "Качество", "Статус")
SORT_ROLE = Qt.ItemDataRole.UserRole + 11
TRACK_ROLE = Qt.ItemDataRole.UserRole + 12

_STATUS_ORDER = {
    "downloading": 0,
    "waiting": 1,
    "paused": 2,
    "error": 3,
    "unavailable": 4,
    "cancelled": 5,
    "skipped": 6,
    "done": 7,
}


class TrackTableModel(QAbstractTableModel):
    selectionSummaryChanged = Signal(int, int)

    def __init__(self, queue, cache, covers: CoverProvider, parent=None):
        super().__init__(parent)
        self.queue = queue
        self.cache = cache
        self.covers = covers
        self._tracks: list[TrackData] = []
        self._rows: dict[str, int] = {}
        self._checked: set[str] = set()
        self._downloaded: dict[str, str] = {}
        self._loaded_covers: set[str] = set()
        self._cover_rows: dict[str, set[int]] = {}
        self._title_font = QFont()
        self._title_font.setWeight(QFont.Weight.DemiBold)
        self.queue.add_listener(self._on_queue_event)
        self.covers.loaded.connect(self._on_cover_loaded)
        self._theme_sub = theme.subscribe_theme(self._on_theme_change)
        self._disposed = False
        self._colors = {}
        self._qcolors = {}
        self._on_theme_change()

    def set_tracks(self, tracks: Sequence[TrackData]) -> None:
        self.beginResetModel()
        self._tracks = list(tracks)
        self._rows = {t.id: i for i, t in enumerate(self._tracks)}
        self._checked.clear()
        self._cover_rows.clear()
        for i, track in enumerate(self._tracks):
            if track.cover_uri:
                self._cover_rows.setdefault(track.cover_uri, set()).add(i)
        self._loaded_covers &= set(self._cover_rows)
        for uri in self._cover_rows:
            if self.covers.store.has(uri, "200x200") or self.covers.cached(uri, "200x200") is not None:
                self._loaded_covers.add(uri)
        try:
            self._downloaded = self.cache.history_quality_map(existing_only=True)
        except Exception:
            self._downloaded = {}
        self.endResetModel()
        self.selectionSummaryChanged.emit(0, len(self._tracks))
        self.covers.prefetch((t.cover_uri for t in self._tracks[:60]), "200x200")

    def tracks(self) -> list[TrackData]:
        return self._tracks

    def track(self, row: int) -> TrackData | None:
        if 0 <= row < len(self._tracks):
            return self._tracks[row]
        return None

    def checked_tracks(self) -> list[TrackData]:
        return [t for t in self._tracks if t.id in self._checked]

    def checked_count(self) -> int:
        return len(self._checked)

    def is_checked(self, track_id: str) -> bool:
        return track_id in self._checked

    def set_all_checked(self, checked: bool) -> None:
        if not self._tracks:
            return
        new = {t.id for t in self._tracks} if checked else set()
        if new == self._checked:
            return
        self._checked = new
        top = self.index(0, COL_CHECK)
        bottom = self.index(len(self._tracks) - 1, COL_CHECK)
        self.dataChanged.emit(top, bottom, [Qt.ItemDataRole.CheckStateRole])
        self.selectionSummaryChanged.emit(len(self._checked), len(self._tracks))

    def set_checked(self, track_ids: Sequence[str], checked: bool) -> None:
        changed_rows: list[int] = []
        for track_id in track_ids:
            if checked:
                self._checked.add(track_id)
            else:
                self._checked.discard(track_id)
            row = self._rows.get(track_id)
            if row is not None:
                changed_rows.append(row)
        for row in changed_rows:
            idx = self.index(row, COL_CHECK)
            self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.CheckStateRole])
        self.selectionSummaryChanged.emit(len(self._checked), len(self._tracks))

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._tracks)

    def columnCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(HEADERS)

    def headerData(self, section: int, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal:
            if role == Qt.ItemDataRole.DisplayRole:
                return HEADERS[section] if 0 <= section < len(HEADERS) else ""
            if role == Qt.ItemDataRole.TextAlignmentRole:
                if section in (COL_CHECK, COL_DURATION, COL_QUALITY, COL_STATUS):
                    return int(Qt.AlignmentFlag.AlignCenter)
                return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            if role == Qt.ItemDataRole.ToolTipRole:
                return {
                    COL_CHECK: "Отметьте треки для скачивания",
                    COL_COVER: "Обложка",
                    COL_QUALITY: "Качество, с которым трек скачан или скачивается",
                    COL_STATUS: "Статус в очереди загрузок",
                }.get(section, "")
        return None

    def flags(self, index: QModelIndex):
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        base = (
            Qt.ItemFlag.ItemIsEnabled
            | Qt.ItemFlag.ItemIsSelectable
            | Qt.ItemFlag.ItemIsDragEnabled
        )
        if index.column() == COL_CHECK:
            base |= Qt.ItemFlag.ItemIsUserCheckable
        return base

    def data(self, index: QModelIndex, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = index.row()
        if row < 0 or row >= len(self._tracks):
            return None
        track = self._tracks[row]
        column = index.column()
        task = self.queue.get(track.id)
        colors = self._colors

        if role == Qt.ItemDataRole.CheckStateRole and column == COL_CHECK:
            return (
                Qt.CheckState.Checked if track.id in self._checked else Qt.CheckState.Unchecked
            )

        if role == Qt.ItemDataRole.DecorationRole and column == COL_COVER:
            if not track.cover_uri:
                # «Не найдено» нечитаемо в миниатюре 40x40 — рисуем нотку.
                return self.covers.placeholder("", "80x80")
            pixmap = self.covers.pixmap(track.cover_uri, "200x200")
            if self.covers.cached(track.cover_uri, "200x200") is not None:
                self._loaded_covers.add(track.cover_uri)
            return pixmap

        if role == Qt.ItemDataRole.DisplayRole:
            if column == COL_ARTIST:
                return track.artists or "Неизвестный исполнитель"
            if column == COL_TITLE:
                return track.title
            if column == COL_ALBUM:
                return track.album or "—"
            if column == COL_DURATION:
                return track.duration_text
            if column == COL_QUALITY:
                return self._quality_text(track, task)
            if column == COL_STATUS:
                return self._status_text(track, task)
            return ""
        if role == TRACK_ROLE:
            return track
        if role == SORT_ROLE:
            if column == COL_CHECK:
                return 1 if track.id in self._checked else 0
            if column == COL_ARTIST:
                return (track.artists or "").casefold()
            if column == COL_TITLE:
                return (track.title or "").casefold()
            if column == COL_ALBUM:
                return (track.album or "").casefold()
            if column == COL_DURATION:
                return int(track.duration_ms or 0)
            if column == COL_QUALITY:
                return self._quality_text(track, task)
            if column == COL_STATUS:
                # Статус «Скачан» определяется только историей с живым файлом;
                # привязка к загруженной обложке ошибочно скрывала статус
                # у треков без cover_uri.
                downloaded = track.id in self._downloaded
                status = task.status.value if task else ("downloaded" if downloaded else "")
                return (_STATUS_ORDER.get(status, 20), track.title.casefold())
            return 0
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if column in (COL_CHECK, COL_COVER):
                return int(Qt.AlignmentFlag.AlignCenter)
            if column in (COL_DURATION, COL_QUALITY, COL_STATUS):
                return int(Qt.AlignmentFlag.AlignCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if role == Qt.ItemDataRole.FontRole and column == COL_TITLE:
            font = QFont(self._title_font)
            if not track.available:
                font.setStrikeOut(False)
            return font
        if role == Qt.ItemDataRole.ForegroundRole:
            if not track.available and column in (COL_ARTIST, COL_TITLE, COL_ALBUM):
                return QColor(colors["faint"])
            if column == COL_STATUS:
                return QColor(self._status_color(track, task))
            if column == COL_QUALITY:
                return QColor(colors["muted"])
            if column == COL_ALBUM:
                return QColor(colors["muted"])
            return None
        if role == Qt.ItemDataRole.ToolTipRole:
            lines = [f"{track.artists} — {track.title}"]
            meta = []
            if track.album:
                meta.append(track.album)
            if track.year:
                meta.append(str(track.year))
            if track.duration_ms:
                meta.append(track.duration_text)
            if meta:
                lines.append(" · ".join(meta))
            if track.isrc:
                lines.append(f"ISRC: {track.isrc}")
            quality = self._quality_text(track, task)
            if quality and quality != "—":
                lines.append(f"Качество: {quality}")
            if task is not None:
                status_line = task.status.label
                if task.status == TaskStatus.DOWNLOADING and task.total:
                    status_line += f" · {task.percent:.0f}%"
                if task.note:
                    status_line += f" · {task.note}"
                lines.append(f"Очередь: {status_line}")
                if task.error:
                    lines.append(f"Ошибка: {task.error}")
                if task.path:
                    lines.append(str(task.path))
            elif track.id in self._downloaded:
                lines.append("Уже скачан ранее")
            if not track.available:
                lines.append(track.unavailable_reason or "Недоступен в вашем регионе")
            return "\n".join(lines)
        if role == Qt.ItemDataRole.SizeHintRole and column == COL_COVER:
            from PySide6.QtCore import QSize
            return QSize(48, 48)
        return None

    def setData(self, index: QModelIndex, value, role=Qt.ItemDataRole.EditRole) -> bool:
        if not index.isValid() or index.column() != COL_CHECK:
            return False
        if role != Qt.ItemDataRole.CheckStateRole:
            return False
        track = self._tracks[index.row()]
        if value in (Qt.CheckState.Checked, Qt.CheckState.Checked.value, 2, True):
            self._checked.add(track.id)
        else:
            self._checked.discard(track.id)
        self.dataChanged.emit(index, index, [Qt.ItemDataRole.CheckStateRole])
        self.selectionSummaryChanged.emit(len(self._checked), len(self._tracks))
        return True

    def _quality_text(self, track: TrackData, task: QueueTask | None) -> str:
        if task is not None and task.quality:
            return _short_quality(task.quality)
        downloaded = self._downloaded.get(track.id)
        if downloaded:
            return _short_quality(downloaded)
        return "—"

    def _status_text(self, track: TrackData, task: QueueTask | None) -> str:
        if task is not None:
            if task.status == TaskStatus.DOWNLOADING and task.total:
                return f"Скачивается · {task.percent:.0f}%"
            if task.status == TaskStatus.WAITING and task.note:
                return "Ожидание повтора"
            if task.status == TaskStatus.ERROR and task.error:
                return "Ошибка"
            return task.status.label
        if not track.available:
            return "Недоступен"
        if track.id in self._downloaded:
            return "Скачан"
        return ""

    def _status_color(self, track: TrackData, task: QueueTask | None) -> str:
        colors = self._colors
        if task is not None:
            if task.status == TaskStatus.DONE:
                return colors["success"]
            if task.status == TaskStatus.SKIPPED:
                return colors["muted"]
            if task.status == TaskStatus.ERROR:
                return colors["danger"]
            if task.status == TaskStatus.UNAVAILABLE:
                return colors["faint"]
            if task.status == TaskStatus.DOWNLOADING:
                return colors["accent"]
            return colors["warning"]
        if not track.available:
            return colors["faint"]
        if track.id in self._downloaded:
            return colors["success"]
        return colors["muted"]

    def _on_queue_event(self, event: QueueEvent, task: QueueTask | None) -> None:
        if self._disposed or task is None:
            return
        if event not in (QueueEvent.TASK_UPDATED, QueueEvent.TASK_ADDED, QueueEvent.TASK_REMOVED):
            return
        row = self._rows.get(task.track_id)
        if row is None:
            return
        if task.status in (TaskStatus.DONE, TaskStatus.SKIPPED) and task.quality:
            if task.path is not None and Path(task.path).exists():
                self._downloaded[task.track_id] = task.quality
            else:
                self._downloaded.pop(task.track_id, None)
        left = self.index(row, COL_QUALITY)
        right = self.index(row, COL_STATUS)
        self.dataChanged.emit(left, right, [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ForegroundRole, Qt.ItemDataRole.ToolTipRole])

    def mark_cover_loaded(self, uri: str) -> None:
        if uri:
            self._loaded_covers.add(uri)

    def _on_cover_loaded(self, uri: str, size: str) -> None:
        if self._disposed or size != "200x200":
            return
        self.mark_cover_loaded(uri)
        rows = self._cover_rows.get(uri)
        if not rows:
            return
        for row in rows:
            cover_idx = self.index(row, COL_COVER)
            self.dataChanged.emit(cover_idx, cover_idx, [Qt.ItemDataRole.DecorationRole])
            status_idx = self.index(row, COL_STATUS)
            self.dataChanged.emit(
                status_idx,
                status_idx,
                [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ForegroundRole],
            )

    def _on_theme_change(self) -> None:
        raw = theme.current_colors()
        self._colors = {
            "faint": QColor(raw["faint"]),
            "muted": QColor(raw["muted"]),
            "success": QColor(raw["success"]),
            "danger": QColor(raw["danger"]),
            "warning": QColor(raw["warning"]),
            "accent": QColor(raw["accent"]),
            "light": QColor(raw["text"]),
        }

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self.queue.remove_listener(self._on_queue_event)
        try:
            self.covers.loaded.disconnect(self._on_cover_loaded)
        except (RuntimeError, TypeError):
            pass
        try:
            self._theme_sub()
        except Exception:
            pass


_SHORT_QUALITY = {
    "mp3_192": "MP3 192",
    "mp3_320": "MP3 320",
    "flac": "FLAC",
}


def short_quality(text: str) -> str:
    """Короткая метка качества («MP3 · 320 кбит/с» → «MP3 320»)."""
    value = (text or "").strip().lower()
    if value in _SHORT_QUALITY:
        return _SHORT_QUALITY[value]
    if "flac" in value:
        return "FLAC"
    text = (text or "").replace("кбит/с", "").replace("·", " ")
    text = " ".join(text.split())
    return text or "—"


# Внутреннее имя оставлено для совместимости с существующими вызовами.
_short_quality = short_quality


class TrackProxyModel(QSortFilterProxyModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setSortRole(SORT_ROLE)
        # Динамическая пересортировка выключена: модель шлёт dataChanged на
        # каждый тик прогресса, и при сортировке по статусу строки постоянно
        # «прыгали». Порядок обновляется при явной сортировке по колонке.
        self.setDynamicSortFilter(False)

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        lv = left.data(SORT_ROLE)
        rv = right.data(SORT_ROLE)
        if isinstance(lv, tuple) and isinstance(rv, tuple):
            return lv < rv
        if lv is None:
            return True
        if rv is None:
            return False
        try:
            return lv < rv
        except TypeError:
            return str(lv) < str(rv)
