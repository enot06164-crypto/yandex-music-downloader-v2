"""Панель информации: конверт пластинки, выходные данные, качества и текст."""

from __future__ import annotations

import asyncio
import logging
from typing import Sequence

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..errors import UserError
from ..models import TrackData
from ..queue import QueueEvent, QueueTask
from . import theme
from .covers import CoverProvider
from .icons import icon
from .widgets import CoverLabel, elide, hline, icon_button, make_button

log = logging.getLogger(__name__)


class InfoPanel(QFrame):
    closeRequested = Signal()
    downloadRequested = Signal(object)
    similarSelected = Signal(object)

    def __init__(self, ctx, covers: CoverProvider, parent=None):
        super().__init__(parent)
        self.setObjectName("InfoPanel")
        self.setFixedWidth(356)
        self.ctx = ctx
        self.covers = covers
        self._track: TrackData | None = None
        self._tasks: set[asyncio.Task] = set()
        self._lyrics_loaded_for: str | None = None
        self._lyrics_text = ""
        self._similar: list[TrackData] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        top = QHBoxLayout()
        top.setContentsMargins(20, 16, 14, 12)
        kicker = QLabel("ИНФОРМАЦИЯ / 01", self)
        kicker.setObjectName("InfoKicker")
        top.addWidget(kicker)
        top.addStretch(1)
        close = icon_button("close", "Скрыть панель", size=15, button_size=28, parent=self)
        close.setAccessibleName("Скрыть панель информации")
        close.clicked.connect(self.closeRequested)
        top.addWidget(close)
        outer.addLayout(top)
        outer.addWidget(hline(self))

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll, 1)
        self.content = QWidget(scroll)
        self.content.setMaximumWidth(self.width())
        self.content.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        scroll.setWidget(self.content)
        self.body_layout = QVBoxLayout(self.content)
        self.body_layout.setContentsMargins(20, 18, 20, 26)
        self.body_layout.setSpacing(10)

        self.cover = CoverLabel(covers, QSize(292, 292), "400x400", self.content)
        self.cover.setObjectName("InfoCover")
        self.cover.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.body_layout.addWidget(self.cover, 0, Qt.AlignmentFlag.AlignHCenter)

        self.title_label = QLabel(self.content)
        self.title_label.setObjectName("InfoTitle")
        self.title_label.setWordWrap(True)
        self.title_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body_layout.addWidget(self.title_label)

        self.artist_label = QLabel(self.content)
        self.artist_label.setObjectName("Muted")
        self.artist_label.setWordWrap(True)
        self.artist_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.body_layout.addWidget(self.artist_label)

        self.meta_label = QLabel(self.content)
        self.meta_label.setObjectName("Faint")
        self.meta_label.setWordWrap(True)
        self.body_layout.addWidget(self.meta_label)

        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        self.download_button = make_button(
            "Скачать", "download", accent=True, parent=self.content, tooltip="Поставить трек в очередь"
        )
        self.download_button.setAccessibleName("Скачать трек")
        self.download_button.clicked.connect(self._download)
        buttons.addWidget(self.download_button, 1)
        self.copy_button = icon_button("copy", "Скопировать ISRC", size=15, parent=self.content)
        self.copy_button.setAccessibleName("Скопировать ISRC")
        self.copy_button.clicked.connect(self._copy_isrc)
        buttons.addWidget(self.copy_button)
        self.body_layout.addLayout(buttons)

        self.queue_label = QLabel(self.content)
        self.queue_label.setObjectName("Faint")
        self.queue_label.setWordWrap(True)
        self.queue_label.hide()
        self.body_layout.addWidget(self.queue_label)

        self.description_label = QLabel(self.content)
        self.description_label.setObjectName("Muted")
        self.description_label.setWordWrap(True)
        self.description_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.description_label.hide()
        self.body_layout.addWidget(self.description_label)

        self.body_layout.addSpacing(4)
        self.body_layout.addWidget(hline(self.content))
        self.meta_box = QWidget(self.content)
        self.meta_layout = QGridLayout(self.meta_box)
        self.meta_layout.setContentsMargins(0, 4, 0, 4)
        self.meta_layout.setHorizontalSpacing(14)
        self.meta_layout.setVerticalSpacing(7)
        self.body_layout.addWidget(self.meta_box)
        self.body_layout.addWidget(hline(self.content))

        self.quality_title = _section_title("ДОСТУПНЫЕ КАЧЕСТВА", self.content)
        self.body_layout.addWidget(self.quality_title)
        self.quality_box = QWidget(self.content)
        self.quality_layout = QVBoxLayout(self.quality_box)
        self.quality_layout.setContentsMargins(0, 0, 0, 0)
        self.quality_layout.setSpacing(5)
        self.body_layout.addWidget(self.quality_box)

        self.lyrics_header = QHBoxLayout()
        self.lyrics_title = _section_title("ТЕКСТ", self.content)
        self.lyrics_header.addWidget(self.lyrics_title)
        self.lyrics_header.addStretch(1)
        self.lyrics_button = make_button("Показать", flat=True, parent=self.content)
        self.lyrics_button.setAccessibleName("Показать текст песни")
        self.lyrics_button.clicked.connect(self._toggle_lyrics)
        self.lyrics_header.addWidget(self.lyrics_button)
        self.body_layout.addLayout(self.lyrics_header)
        self.lyrics_edit = QPlainTextEdit(self.content)
        self.lyrics_edit.setReadOnly(True)
        self.lyrics_edit.setMinimumHeight(180)
        self.lyrics_edit.setMaximumHeight(320)
        self.lyrics_edit.hide()
        self.body_layout.addWidget(self.lyrics_edit)

        self.similar_title = _section_title("ПОХОЖИЕ ТРЕКИ", self.content)
        self.body_layout.addWidget(self.similar_title)
        self.similar_box = QWidget(self.content)
        self.similar_layout = QVBoxLayout(self.similar_box)
        self.similar_layout.setContentsMargins(0, 0, 0, 0)
        self.similar_layout.setSpacing(0)
        self.body_layout.addWidget(self.similar_box)
        self.similar_title.hide()
        self.similar_box.hide()
        self.body_layout.addStretch(1)

        self.empty = QWidget(self.content)
        empty_layout = QVBoxLayout(self.empty)
        empty_layout.setContentsMargins(0, 30, 0, 18)
        empty_layout.setSpacing(12)
        empty_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_icon = QFrame(self.empty)
        empty_icon.setObjectName("EmptyIcon")
        empty_icon.setFixedSize(76, 76)
        empty_icon_layout = QVBoxLayout(empty_icon)
        empty_icon_layout.setContentsMargins(0, 0, 0, 0)
        empty_icon_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_icon_label = QLabel(empty_icon)
        empty_icon_label.setPixmap(
            icon("music", theme.current_colors()["accent_deep"], 32).pixmap(32, 32)
        )
        empty_icon_layout.addWidget(empty_icon_label)
        empty_layout.addWidget(empty_icon, 0, Qt.AlignmentFlag.AlignHCenter)
        empty_text = QLabel("Выберите трек,\nчтобы открыть конверт", self.empty)
        empty_text.setObjectName("Muted")
        empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_text.setWordWrap(True)
        empty_layout.addWidget(empty_text, 0, Qt.AlignmentFlag.AlignHCenter)
        self.body_layout.insertWidget(0, self.empty)
        self._set_visible_details(False)

        self.ctx.queue.add_listener(self._on_queue_event)

    # ------------------------------------------------------------------ public
    def set_track(self, track: TrackData | None) -> None:
        self._track = track
        self._cancel_tasks()
        self._lyrics_loaded_for = None
        self._lyrics_text = ""
        self.lyrics_edit.clear()
        self.lyrics_edit.hide()
        self.lyrics_button.setText("Показать")
        if track is None:
            self.empty.show()
            self._set_visible_details(False)
            return
        self.empty.hide()
        self._set_visible_details(True)
        self.cover.set_cover(track.cover_uri, "400x400")
        self.title_label.setText(track.title or "Без названия")
        self.artist_label.setText(track.artists or "Неизвестный исполнитель")
        meta_parts = []
        if track.album:
            meta_parts.append(track.album)
        if track.year:
            meta_parts.append(str(track.year))
        if track.duration_ms:
            meta_parts.append(track.duration_text)
        if track.is_episode:
            meta_parts.append(track.status_kind_label)
        self.meta_label.setText(" · ".join(meta_parts))
        self.meta_label.setVisible(bool(meta_parts))

        self.description_label.setText(track.description or "")
        self.description_label.setVisible(bool(track.description))
        if track.description:
            self.description_label.setToolTip(track.description)

        self._rebuild_meta(track)
        self._rebuild_quality_loading()
        self._clear_layout(self.quality_layout)
        loading = QLabel("Читаю выходные данные…", self.quality_box)
        loading.setObjectName("Faint")
        self.quality_layout.addWidget(loading)
        self._clear_layout(self.similar_layout)
        self.similar_title.hide()
        self.similar_box.hide()
        self.lyrics_title.setVisible(track.lyrics_available)
        self.lyrics_button.setVisible(track.lyrics_available)
        self.copy_button.setEnabled(bool(track.isrc))
        self.download_button.setEnabled(track.available)
        if not track.available:
            self.download_button.setText("Недоступен")
        else:
            self.download_button.setText("Скачать")
        self._update_queue_label(self.ctx.queue.get(track.id))
        self._start(self._load_quality(track))
        self._start(self._load_similar(track))

    def dispose(self) -> None:
        self._cancel_tasks()
        self.ctx.queue.remove_listener(self._on_queue_event)

    # ------------------------------------------------------------------ ui helpers
    def _set_visible_details(self, visible: bool) -> None:
        for widget in (
            self.cover,
            self.title_label,
            self.artist_label,
            self.meta_label,
            self.meta_box,
            self.quality_title,
            self.quality_box,
            self.lyrics_title,
            self.lyrics_button,
            self.similar_title,
            self.description_label,
        ):
            widget.setVisible(visible)
        for widget in (self.download_button, self.copy_button):
            widget.setVisible(visible)
        self.queue_label.setVisible(False)
        if not visible:
            self.lyrics_edit.hide()
            self.similar_box.hide()

    def _rebuild_meta(self, track: TrackData) -> None:
        self._clear_layout(self.meta_layout)
        rows: list[tuple[str, str]] = []
        if track.album:
            rows.append(("АЛЬБОМ", track.album))
        if track.album_artist and track.album_artist != track.artists:
            rows.append(("ИСПОЛНИТЕЛЬ", track.album_artist))
        if track.year:
            rows.append(("ГОД", str(track.year)))
        if track.genre:
            rows.append(("ЖАНР", track.genre))
        if track.isrc:
            rows.append(("ISRC", track.isrc))
        if track.kind != "track":
            rows.append(("ТИП", track.status_kind_label))
        if track.disc and track.disc_total and track.disc_total > 1:
            rows.append(("ДИСК", f"{track.disc} из {track.disc_total}"))
        if track.num:
            rows.append(("НОМЕР", str(track.num)))
        for i, (key, value) in enumerate(rows):
            key_label = QLabel(key, self.meta_box)
            key_label.setObjectName("Faint")
            value_label = QLabel(value, self.meta_box)
            value_label.setWordWrap(True)
            value_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.meta_layout.addWidget(key_label, i, 0, Qt.AlignmentFlag.AlignTop)
            self.meta_layout.addWidget(value_label, i, 1)
        self.meta_box.setVisible(bool(rows))
        self.meta_layout.setColumnStretch(1, 1)

    def _rebuild_quality_loading(self) -> None:
        self.quality_box.setVisible(True)
        self.quality_title.setVisible(True)

    def _populate_quality(self, data: dict) -> None:
        self._clear_layout(self.quality_layout)
        items = data.get("items") or []
        if not items:
            label = QLabel("Нет данных о качестве", self.quality_box)
            label.setObjectName("Faint")
            self.quality_layout.addWidget(label)
            return
        c = theme.current_colors()
        mono = theme.mono_family()
        for item in items:
            row = QWidget(self.quality_box)
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            layout.setSpacing(8)
            code = str(item.get("codec", "")).upper()
            label = QLabel(item.get("label", ""), row)
            available = bool(item.get("available"))
            if item.get("codec") == "flac" and available:
                label.setStyleSheet(
                    f"color: {c['accent_deep']}; border: 1px solid {c['accent']};"
                    f" padding: 2px 7px; font-family: \"{mono}\"; font-size: 9px;"
                    " font-weight: 700; letter-spacing: 0.6px;"
                )
            else:
                label.setStyleSheet(
                    f"color: {c['text'] if available else c['faint']};"
                    f" background: {c['panel2']}; border: 1px solid {c['border']};"
                    f" padding: 2px 7px; font-family: \"{mono}\"; font-size: 9px;"
                    " letter-spacing: 0.4px;"
                )
            layout.addWidget(label)
            if code:
                code_label = QLabel(code, row)
                code_label.setObjectName("Faint")
                layout.addWidget(code_label)
            layout.addStretch(1)
            self.quality_layout.addWidget(row)

    def _populate_similar(self, tracks: Sequence[TrackData]) -> None:
        self._clear_layout(self.similar_layout)
        self._similar = list(tracks[:6])
        if not self._similar:
            self.similar_title.hide()
            self.similar_box.hide()
            return
        c = theme.current_colors()
        for index, track in enumerate(self._similar, start=1):
            button = QPushButton(self.similar_box)
            button.setProperty("similar", True)
            button.setAccessibleName(f"Похожий трек: {track.artists} — {track.title}")
            button.setIcon(icon("music", c["muted"], 13))
            button.setIconSize(QSize(13, 13))
            text = f"{index:02d}   {track.artists} — {track.title}"
            button.setText(elide(text, button, max(120, self.width() - 94)))
            button.setToolTip(f"{track.artists} — {track.title}\n{track.album}")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            button.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            button.clicked.connect(lambda _=False, t=track: self.similarSelected.emit(t))
            self.similar_layout.addWidget(button)
        self.similar_title.show()
        self.similar_box.show()

    def _update_queue_label(self, task: QueueTask | None) -> None:
        if self._track is None:
            return
        if task is None:
            downloaded = self.ctx.cache.history_get(self._track.id)
            if downloaded is not None and downloaded.exists:
                self.queue_label.setText(f"В АРХИВЕ · {downloaded.quality} · {downloaded.path}")
                self.queue_label.setToolTip(downloaded.path)
                self.queue_label.show()
            else:
                self.queue_label.hide()
            return
        text = f"ОЧЕРЕДЬ · {task.status.label.upper()}"
        if task.status.value == "downloading" and task.total:
            text += f" · {task.percent:.0f}%"
        if task.note:
            text += f" · {task.note}"
        if task.error:
            text += f" · {task.error}"
        self.queue_label.setText(text)
        self.queue_label.setToolTip(str(task.path) if task.path else "")
        self.queue_label.show()

    # ------------------------------------------------------------------ actions
    def _download(self) -> None:
        if self._track is None:
            return
        if not self._track.available:
            self.ctx.notify(self._track.unavailable_reason or "Трек недоступен.", "warning")
            return
        added = self.ctx.queue.add_tracks([self._track])
        if added:
            self.ctx.notify(f"В очередь: {self._track.artists} — {self._track.title}", "success")
        else:
            self.ctx.notify("Трек уже есть в очереди.", "info")

    def _copy_isrc(self) -> None:
        if self._track and self._track.isrc:
            QGuiApplication.clipboard().setText(self._track.isrc)
            self.ctx.notify("ISRC скопирован.", "info")

    def _toggle_lyrics(self) -> None:
        if self._track is None:
            return
        if self.lyrics_edit.isVisible():
            self.lyrics_edit.hide()
            self.lyrics_button.setText("Показать")
            return
        if self._lyrics_loaded_for == self._track.id:
            self.lyrics_edit.show()
            self.lyrics_button.setText("Скрыть")
            return
        self.lyrics_button.setEnabled(False)
        self.lyrics_button.setText("Загрузка…")
        self._start(self._load_lyrics(self._track))

    # ------------------------------------------------------------------ async
    def _start(self, coro) -> None:
        task = asyncio.ensure_future(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _cancel_tasks(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        self._tasks.clear()

    async def _load_quality(self, track: TrackData) -> None:
        api = self.ctx.api
        if api is None:
            self._populate_quality({"items": []})
            return
        try:
            data = await api.quality_details(track.id)
        except asyncio.CancelledError:
            raise
        except UserError as exc:
            log.info("Качества для %s: %s", track.id, exc.message)
            data = {"items": []}
        except Exception:
            log.exception("Не удалось получить качества трека %s", track.id)
            data = {"items": []}
        if self._track is not track:
            return
        self._populate_quality(data)

    async def _load_similar(self, track: TrackData) -> None:
        api = self.ctx.api
        if api is None:
            return
        try:
            tracks = await api.track_similar(track.id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.info("Похожие для %s недоступны: %s", track.id, exc)
            return
        if self._track is not track:
            return
        self._populate_similar(tracks)

    async def _load_lyrics(self, track: TrackData) -> None:
        api = self.ctx.api
        try:
            text = await api.track_lyrics(track.id, lrc=True) if api else ""
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.info("Текст для %s недоступен: %s", track.id, exc)
            text = ""
        if self._track is not track:
            return
        self.lyrics_button.setEnabled(True)
        if not text:
            self.lyrics_button.setText("Нет текста")
            self.ctx.notify("Текст песни недоступен.", "info")
            return
        self._lyrics_text = text
        self._lyrics_loaded_for = track.id
        self.lyrics_edit.setPlainText(text)
        self.lyrics_edit.show()
        self.lyrics_button.setText("Скрыть")

    # ------------------------------------------------------------------ events
    def _on_queue_event(self, event: QueueEvent, task: QueueTask | None) -> None:
        if task is None or self._track is None or task.track_id != self._track.id:
            return
        if event in (QueueEvent.TASK_UPDATED, QueueEvent.TASK_ADDED, QueueEvent.TASK_REMOVED):
            self._update_queue_label(task if event != QueueEvent.TASK_REMOVED else None)

    @staticmethod
    def _clear_layout(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()


def _section_title(text: str, parent: QWidget) -> QLabel:
    label = QLabel(text, parent)
    label.setObjectName("InfoSectionTitle")
    return label
