"""Нижняя панель очереди: транспортная строка в духе hi-fi."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QProgressBar, QSizePolicy, QVBoxLayout, QWidget

from ..models import format_size
from ..queue import QueueEvent, QueueStats, QueueTask
from . import theme
from .icons import icon
from .widgets import icon_button, make_button


class BottomBar(QWidget):
    openQueueRequested = Signal()

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.setObjectName("BottomBar")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.ctx = ctx
        self.setFixedHeight(64)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(18, 10, 14, 10)
        outer.setSpacing(14)

        self.queue_icon = QLabel(self)
        self.queue_icon.setObjectName("QueuePill")
        self.queue_icon.setFixedSize(34, 34)
        self.queue_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(self.queue_icon)

        text_box = QVBoxLayout()
        text_box.setContentsMargins(0, 0, 0, 0)
        text_box.setSpacing(1)
        top_stats = QHBoxLayout()
        top_stats.setContentsMargins(0, 0, 0, 0)
        top_stats.setSpacing(10)
        self.summary = QLabel("ОЧЕРЕДЬ ПУСТА", self)
        self.summary.setObjectName("QueueSummary")
        top_stats.addWidget(self.summary)
        self.waiting_label = QLabel("", self)
        self.waiting_label.setObjectName("Faint")
        top_stats.addWidget(self.waiting_label)
        self.done_label = QLabel("", self)
        self.done_label.setObjectName("Faint")
        top_stats.addWidget(self.done_label)
        self.error_label = QLabel("", self)
        self.error_label.setObjectName("QueueError")
        top_stats.addWidget(self.error_label)
        top_stats.addStretch(1)
        text_box.addLayout(top_stats)

        self.active_label = QLabel("", self)
        self.active_label.setObjectName("Faint")
        self.active_label.setTextFormat(Qt.TextFormat.PlainText)
        self.active_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        text_box.addWidget(self.active_label)
        outer.addLayout(text_box, 2)

        self.progress = QProgressBar(self)
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        self.progress.setMinimumWidth(120)
        self.progress.setMaximumWidth(380)
        self.progress.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        outer.addWidget(self.progress, 1)

        self.speed = QLabel("", self)
        self.speed.setObjectName("Faint")
        self.speed.setMinimumWidth(76)
        self.speed.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        outer.addWidget(self.speed)

        self.pause_button = icon_button("pause", "Пауза всех загрузок", size=15, button_size=30, parent=self)
        self.pause_button.clicked.connect(self._toggle_pause)
        outer.addWidget(self.pause_button)
        self.cancel_button = icon_button("cancel", "Отменить все загрузки", size=15, button_size=30, parent=self)
        self.cancel_button.clicked.connect(self.ctx.queue.cancel_all)
        outer.addWidget(self.cancel_button)
        self.open_button = make_button("Открыть очередь", "forward", flat=True, parent=self)
        self.open_button.clicked.connect(self.openQueueRequested)
        outer.addWidget(self.open_button)
        self._stats = QueueStats()
        self._refresh_icon()
        self.ctx.queue.add_listener(self._on_queue_event)
        self.update_stats()

    # ------------------------------------------------------------------ updates
    def _refresh_icon(self) -> None:
        c = theme.current_colors()
        self.queue_icon.setPixmap(icon("queue", c["accent_text"], 18).pixmap(18, 18))
        self.cancel_button.setIcon(icon("cancel", c["bar_text"], 15))
        self.open_button.setIcon(icon("forward", c["bar_text"], 16))

    def _on_queue_event(self, event: QueueEvent, task: QueueTask | None) -> None:
        if event == QueueEvent.STATS:
            self.update_stats()
        elif event in (
            QueueEvent.TASK_ADDED,
            QueueEvent.TASK_REMOVED,
            QueueEvent.PAUSED_ALL,
            QueueEvent.RESUMED_ALL,
        ):
            self.update_stats()
        elif task is not None and task.status.value in ("done", "skipped", "error", "unavailable", "downloading"):
            self.update_stats()

    def update_stats(self) -> None:
        stats = self.ctx.queue.stats()
        self._stats = stats
        active = stats.waiting + stats.downloading + stats.paused
        if stats.total == 0:
            self.summary.setText("ОЧЕРЕДЬ ПУСТА")
            self.waiting_label.setText("")
            self.done_label.setText("")
            self.error_label.setText("")
            self.speed.setText("")
            self.active_label.setText("Отметьте треки и нажмите «Скачать»")
            self.progress.setValue(0)
            self.pause_button.setEnabled(False)
            self.cancel_button.setEnabled(False)
            self.open_button.setEnabled(True)
            return
        if stats.downloading:
            self.summary.setText(f"ИДЁТ ЗАГРУЗКА · {stats.downloading}")
        elif stats.paused:
            self.summary.setText(f"ПАУЗА · {stats.paused}")
        elif stats.waiting:
            self.summary.setText(f"В ОЧЕРЕДИ · {stats.waiting}")
        else:
            self.summary.setText("СЕССИЯ ЗАВЕРШЕНА")
        self.waiting_label.setText(f"АКТИВНЫХ {active}" if active else "")
        self.done_label.setText(f"ГОТОВО {stats.finished}" if stats.finished else "")
        self.error_label.setText(f"ОШИБКИ {stats.error}" if stats.error else "")
        self.speed.setText(stats.speed_text if stats.downloading else "")
        self.progress.setValue(int(stats.percent * 10))
        paused_all = self.ctx.queue.is_paused_all()
        self.pause_button.setIcon(
            icon("play" if paused_all else "pause", theme.current_colors()["bar_text"], 15)
        )
        self.pause_button.setToolTip("Продолжить все" if paused_all else "Пауза всех загрузок")
        self.pause_button.setEnabled(bool(active))
        self.cancel_button.setEnabled(bool(active))
        self.active_label.setText(self._active_text(active))
        if stats.downloading:
            self.active_label.setToolTip("\n".join(
                f"{t.track.artists} — {t.track.title} · {t.percent:.0f}%"
                for t in self.ctx.queue.active_tasks()
            ))
        else:
            self.active_label.setToolTip("")

    def _active_text(self, active: int) -> str:
        tasks = self.ctx.queue.active_tasks()
        if tasks:
            parts = []
            for task in tasks[:2]:
                piece = f"{task.track.artists} — {task.track.title}"
                if task.total:
                    piece += f" · {task.percent:.0f}%"
                parts.append(piece)
            if len(tasks) > 2:
                parts.append(f"ещё {len(tasks) - 2}")
            return "   /   ".join(parts)
        if active:
            return "Загрузки возобновятся после паузы"
        done_bytes = sum(t.size for t in self.ctx.queue.tasks if t.size)
        if done_bytes:
            return f"За сессию скачано {format_size(done_bytes)}"
        return ""

    def _toggle_pause(self) -> None:
        if self.ctx.queue.is_paused_all():
            self.ctx.queue.resume_all()
        else:
            self.ctx.queue.pause_all()

    def apply_theme(self) -> None:
        self._refresh_icon()
        self.pause_button.setIcon(
            icon(
                "play" if self.ctx.queue.is_paused_all() else "pause",
                theme.current_colors()["bar_text"],
                15,
            )
        )
        self.open_button.setIcon(icon("forward", theme.current_colors()["bar_text"], 16))
        self.update_stats()
