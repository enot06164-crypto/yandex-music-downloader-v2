"""Очередь загрузок: планировщик, пауза/возобновление, повторы.

Очередь живёт в том же asyncio-цикле, что и интерфейс (qasync), поэтому
слушатели событий вызываются прямо из цикла и могут обновлять Qt-модели.
"""

from __future__ import annotations

import asyncio
import enum
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable

from .cache import Cache
from .config import Config
from .downloader import DownloadResult, Downloader
from .errors import (
    AuthExpiredError,
    CancelledByUser,
    DownloadTransientError,
    PausedByUser,
    RateLimitedError,
    UserError,
    translate_api_error,
)
from .models import TrackData, format_speed

log = logging.getLogger(__name__)


class TaskStatus(str, enum.Enum):
    WAITING = "waiting"
    DOWNLOADING = "downloading"
    PAUSED = "paused"
    DONE = "done"
    SKIPPED = "skipped"
    ERROR = "error"
    UNAVAILABLE = "unavailable"
    CANCELLED = "cancelled"

    @property
    def is_active(self) -> bool:
        return self in (TaskStatus.WAITING, TaskStatus.DOWNLOADING, TaskStatus.PAUSED)

    @property
    def is_finished(self) -> bool:
        return not self.is_active

    @property
    def label(self) -> str:
        return {
            TaskStatus.WAITING: "В очереди",
            TaskStatus.DOWNLOADING: "Скачивается",
            TaskStatus.PAUSED: "Пауза",
            TaskStatus.DONE: "Готово",
            TaskStatus.SKIPPED: "Пропущен",
            TaskStatus.ERROR: "Ошибка",
            TaskStatus.UNAVAILABLE: "Недоступен",
            TaskStatus.CANCELLED: "Отменён",
        }[self]


class QueueEvent(str, enum.Enum):
    TASK_ADDED = "task_added"
    TASK_UPDATED = "task_updated"
    TASK_REMOVED = "task_removed"
    STATS = "stats"
    PAUSED_ALL = "paused_all"
    RESUMED_ALL = "resumed_all"


class TaskControl:
    """Управление одной загрузкой: проверяется в потоке скачивания."""

    __slots__ = ("_pause", "_cancel")

    def __init__(self) -> None:
        self._pause = False
        self._cancel = False

    def check(self) -> None:
        if self._cancel:
            raise CancelledByUser()
        if self._pause:
            raise PausedByUser()

    def is_cancelled(self) -> bool:
        return self._cancel

    @property
    def is_paused(self) -> bool:
        return self._pause

    def pause(self) -> None:
        if not self._cancel:
            self._pause = True

    def resume(self) -> None:
        self._pause = False

    def cancel(self) -> None:
        self._cancel = True


@dataclass(slots=True)
class QueueTask:
    track: TrackData
    status: TaskStatus = TaskStatus.WAITING
    paused: bool = False
    progress: int = 0
    total: int = 0
    speed: float = 0.0
    attempts: int = 0
    max_attempts: int = 3
    error: str = ""
    note: str = ""
    quality: str = ""
    path: Path | None = None
    size: int = 0
    added_at: float = field(default_factory=time.time)
    started_at: float = 0.0
    finished_at: float = 0.0
    retry_at: float = 0.0
    preview: bool = False
    control: TaskControl = field(default_factory=TaskControl, repr=False, compare=False)
    remove_after: bool = False
    quality_override: str | None = None

    @property
    def track_id(self) -> str:
        return self.track.id

    @property
    def percent(self) -> float:
        if self.status == TaskStatus.DONE:
            return 100.0
        if self.total <= 0:
            return 0.0
        return max(0.0, min(100.0, self.progress * 100.0 / self.total))

    @property
    def speed_text(self) -> str:
        if self.status != TaskStatus.DOWNLOADING:
            return ""
        return format_speed(self.speed)

    @property
    def size_text(self) -> str:
        if not self.total:
            return ""
        from .models import format_size

        return f"{format_size(self.progress)} / {format_size(self.total)}"

    @property
    def eta_text(self) -> str:
        if self.status != TaskStatus.DOWNLOADING or self.speed <= 0 or self.total <= 0:
            return ""
        left = max(0, self.total - self.progress)
        seconds = int(left / self.speed)
        if seconds < 60:
            return f"{seconds} с"
        minutes, secs = divmod(seconds, 60)
        if minutes < 60:
            return f"{minutes}:{secs:02d}"
        hours, minutes = divmod(minutes, 60)
        return f"{hours}:{minutes:02d}:{secs:02d}"


@dataclass(slots=True)
class QueueStats:
    total: int = 0
    waiting: int = 0
    downloading: int = 0
    paused: int = 0
    done: int = 0
    skipped: int = 0
    error: int = 0
    unavailable: int = 0
    cancelled: int = 0
    downloaded_bytes: int = 0
    total_bytes: int = 0
    speed: float = 0.0

    @property
    def active(self) -> int:
        return self.waiting + self.downloading + self.paused

    @property
    def finished(self) -> int:
        return self.done + self.skipped + self.unavailable

    @property
    def percent(self) -> float:
        if not self.total_bytes:
            return 0.0
        return max(0.0, min(100.0, self.downloaded_bytes * 100.0 / self.total_bytes))

    @property
    def speed_text(self) -> str:
        return format_speed(self.speed)

    def as_dict(self) -> dict[str, int | float]:
        return {
            "total": self.total,
            "waiting": self.waiting,
            "downloading": self.downloading,
            "paused": self.paused,
            "done": self.done,
            "skipped": self.skipped,
            "error": self.error,
            "unavailable": self.unavailable,
            "cancelled": self.cancelled,
            "downloaded_bytes": self.downloaded_bytes,
            "total_bytes": self.total_bytes,
            "speed": self.speed,
        }


Listener = Callable[[QueueEvent, QueueTask | None], None]


class QueueManager:
    """Планировщик загрузок с изменяемой параллельностью."""

    def __init__(self, downloader: Downloader, config: Config, cache: Cache):
        self.downloader = downloader
        self.config = config
        self.cache = cache
        self._tasks: list[QueueTask] = []
        self._by_id: dict[str, QueueTask] = {}
        self._content: dict[str, str] = {}
        self._running: dict[str, asyncio.Task[None]] = {}
        self._listeners: list[Listener] = []
        self._wake = asyncio.Event()
        self._runner: asyncio.Task[None] | None = None
        self._closed = False
        self._last_stats_emit = 0.0
        self._last_bytes = 0
        self._last_measure = time.monotonic()
        self._measured_speed = 0.0

    # ------------------------------------------------------------------ listeners
    def add_listener(self, listener: Listener) -> None:
        if listener not in self._listeners:
            self._listeners.append(listener)

    def remove_listener(self, listener: Listener) -> None:
        try:
            self._listeners.remove(listener)
        except ValueError:
            pass

    def _emit(self, event: QueueEvent, task: QueueTask | None = None, *, stats: bool = False) -> None:
        for listener in list(self._listeners):
            try:
                listener(event, task)
            except Exception:
                log.exception("Ошибка слушателя очереди")
        if event is not QueueEvent.STATS and stats:
            self._emit_stats(force=True)

    def _emit_stats(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_stats_emit < 0.45:
            return
        self._last_stats_emit = now
        for listener in list(self._listeners):
            try:
                listener(QueueEvent.STATS, None)
            except Exception:
                log.exception("Ошибка слушателя статистики очереди")

    # ------------------------------------------------------------------ lifecycle
    def start(self) -> None:
        if self._runner is None or self._runner.done():
            self._closed = False
            self._runner = asyncio.create_task(self._pump(), name="queue-pump")

    async def stop(self) -> None:
        self._closed = True
        self.cancel_all()
        self._wake.set()
        runner, self._runner = self._runner, None
        if runner is not None:
            runner.cancel()
            try:
                await runner
            except (asyncio.CancelledError, Exception):
                pass
        for task in list(self._running.values()):
            task.cancel()
        if self._running:
            try:
                await asyncio.gather(*self._running.values(), return_exceptions=True)
            except Exception:
                pass
        self._running.clear()

    def wake(self) -> None:
        self._wake.set()

    # ------------------------------------------------------------------ access
    @property
    def tasks(self) -> list[QueueTask]:
        return self._tasks

    def get(self, track_id: str) -> QueueTask | None:
        return self._by_id.get(track_id)

    def task_count(self) -> int:
        return len(self._tasks)

    def stats(self) -> QueueStats:
        s = QueueStats()
        s.total = len(self._tasks)
        for task in self._tasks:
            if task.status == TaskStatus.WAITING:
                s.waiting += 1
            elif task.status == TaskStatus.DOWNLOADING:
                s.downloading += 1
            elif task.status == TaskStatus.PAUSED:
                s.paused += 1
            elif task.status == TaskStatus.DONE:
                s.done += 1
            elif task.status == TaskStatus.SKIPPED:
                s.skipped += 1
            elif task.status == TaskStatus.ERROR:
                s.error += 1
            elif task.status == TaskStatus.UNAVAILABLE:
                s.unavailable += 1
            elif task.status == TaskStatus.CANCELLED:
                s.cancelled += 1
            s.total_bytes += max(task.total, task.progress)
            s.downloaded_bytes += task.progress
        s.speed = self._measured_speed
        return s

    def active_tasks(self) -> list[QueueTask]:
        return [t for t in self._tasks if t.status == TaskStatus.DOWNLOADING]

    def is_paused_all(self) -> bool:
        active = [t for t in self._tasks if t.status in (TaskStatus.WAITING, TaskStatus.DOWNLOADING, TaskStatus.PAUSED)]
        return bool(active) and all(t.paused for t in active)

    # ------------------------------------------------------------------ add
    @staticmethod
    def _content_key(track: TrackData) -> str:
        bucket = int((track.duration_ms or 0) // 2000)
        return f"{(track.artists or '').casefold()}|{(track.title or '').casefold()}|{bucket}"

    def add_tracks(
        self,
        tracks: Iterable[TrackData],
        *,
        quality: str | None = None,
        allow_finished: bool = False,
    ) -> int:
        added = 0
        for track in tracks:
            if not track or not track.id:
                continue
            existing = self._by_id.get(track.id)
            if existing is not None:
                if not allow_finished or existing.status.is_active:
                    continue
                if existing.status == TaskStatus.DOWNLOADING:
                    continue
                self._reset_task(existing, quality)
                existing.status = TaskStatus.WAITING
                existing.paused = False
                self._emit(QueueEvent.TASK_UPDATED, existing, stats=True)
                self._wake.set()
                continue
            content_key = self._content_key(track)
            if content_key in self._content and not allow_finished:
                continue
            task = QueueTask(track=track, quality_override=quality)
            self._tasks.append(task)
            self._by_id[track.id] = task
            self._content[content_key] = track.id
            added += 1
            self._emit(QueueEvent.TASK_ADDED, task)
        if added:
            self._emit_stats(force=True)
            self.start()
            self._wake.set()
        return added

    def add_track(self, track: TrackData, *, quality: str | None = None) -> QueueTask | None:
        before = len(self._tasks)
        self.add_tracks([track], quality=quality, allow_finished=True)
        return self._tasks[before] if len(self._tasks) > before else self._by_id.get(track.id)

    # ------------------------------------------------------------------ control
    def _reset_task(self, task: QueueTask, quality: str | None = None) -> None:
        task.attempts = 0
        task.error = ""
        task.note = ""
        task.progress = 0
        task.total = 0
        task.speed = 0.0
        task.retry_at = 0.0
        task.started_at = 0.0
        task.finished_at = 0.0
        task.control = TaskControl()
        task.paused = False
        task.remove_after = False
        if quality is not None:
            task.quality_override = quality

    def pause_task(self, track_id: str) -> None:
        task = self._by_id.get(track_id)
        if task is None:
            return
        if task.status == TaskStatus.DOWNLOADING:
            task.control.pause()
            task.paused = True
        elif task.status == TaskStatus.WAITING:
            task.paused = True
            task.status = TaskStatus.PAUSED
            self._emit(QueueEvent.TASK_UPDATED, task, stats=True)

    def resume_task(self, track_id: str) -> None:
        task = self._by_id.get(track_id)
        if task is None:
            return
        if task.status not in (TaskStatus.PAUSED, TaskStatus.DOWNLOADING):
            return
        # DOWNLOADING-задача может быть уже поставлена на паузу через control.pause(),
        # но ещё не успеть обработать PausedByUser. Такую задачу тоже возобновляем.
        if task.status == TaskStatus.DOWNLOADING and not task.paused and not task.control.is_paused:
            return
        task.paused = False
        task.control.resume()
        if task.status == TaskStatus.PAUSED:
            task.status = TaskStatus.WAITING
            task.retry_at = 0.0
        self._emit(QueueEvent.TASK_UPDATED, task, stats=True)
        self._wake.set()

    def cancel_task(self, track_id: str) -> None:
        task = self._by_id.get(track_id)
        if task is None:
            return
        if task.status == TaskStatus.DOWNLOADING:
            task.control.cancel()
        elif task.status.is_active:
            task.status = TaskStatus.CANCELLED
            task.finished_at = time.time()
            task.paused = False
            self._emit(QueueEvent.TASK_UPDATED, task, stats=True)

    def retry_task(self, track_id: str, *, force: bool = False) -> None:
        task = self._by_id.get(track_id)
        if task is None:
            return
        if task.status == TaskStatus.DOWNLOADING:
            return
        if not force and task.status not in (TaskStatus.ERROR, TaskStatus.CANCELLED, TaskStatus.UNAVAILABLE):
            return
        self._reset_task(task)
        task.status = TaskStatus.WAITING
        self._emit(QueueEvent.TASK_UPDATED, task, stats=True)
        self.start()
        self._wake.set()

    def remove_task(self, track_id: str) -> None:
        task = self._by_id.get(track_id)
        if task is None:
            return
        if task.status == TaskStatus.DOWNLOADING:
            task.remove_after = True
            task.control.cancel()
            return
        self._remove(task)

    def _remove(self, task: QueueTask) -> None:
        try:
            self._tasks.remove(task)
        except ValueError:
            return
        self._by_id.pop(task.track_id, None)
        self._content.pop(self._content_key(task.track), None)
        self._emit(QueueEvent.TASK_REMOVED, task, stats=True)

    def pause_all(self) -> None:
        for task in self._tasks:
            if task.status == TaskStatus.DOWNLOADING:
                task.control.pause()
                task.paused = True
            elif task.status == TaskStatus.WAITING:
                task.paused = True
                task.status = TaskStatus.PAUSED
        self._emit(QueueEvent.PAUSED_ALL, None, stats=True)

    def resume_all(self) -> None:
        for task in self._tasks:
            if task.status in (TaskStatus.PAUSED, TaskStatus.DOWNLOADING):
                task.paused = False
                task.control.resume()
                if task.status == TaskStatus.PAUSED:
                    task.status = TaskStatus.WAITING
                    task.retry_at = 0.0
        self._emit(QueueEvent.RESUMED_ALL, None, stats=True)
        self._wake.set()

    def cancel_all(self) -> None:
        changed = []
        for task in self._tasks:
            if task.status == TaskStatus.DOWNLOADING:
                task.control.cancel()
                changed.append(task)
            elif task.status.is_active:
                task.status = TaskStatus.CANCELLED
                task.finished_at = time.time()
                task.paused = False
                changed.append(task)
        # Каждая задача получает своё событие: иначе строки очереди
        # оставались в старых статусах до следующего статистического события.
        for task in changed:
            self._emit(QueueEvent.TASK_UPDATED, task)
        self._emit_stats(force=True)

    def retry_failed(self) -> int:
        count = 0
        for task in self._tasks:
            if task.status in (TaskStatus.ERROR, TaskStatus.CANCELLED):
                self._reset_task(task)
                task.status = TaskStatus.WAITING
                count += 1
                self._emit(QueueEvent.TASK_UPDATED, task)
        if count:
            self.start()
            self._wake.set()
            self._emit_stats(force=True)
        return count

    def clear_finished(self) -> int:
        removed = 0
        for task in list(self._tasks):
            if task.status.is_finished:
                self._remove(task)
                removed += 1
        return removed

    # ------------------------------------------------------------------ pump
    async def _pump(self) -> None:
        log.debug("Планировщик очереди запущен")
        try:
            while not self._closed:
                now = time.monotonic()
                active = len(self._running)
                limit = max(1, int(self.config.parallel))
                started = False
                if active < limit:
                    for task in self._tasks:
                        if len(self._running) >= limit:
                            break
                        if task.status != TaskStatus.WAITING or task.paused or task.remove_after:
                            continue
                        if task.retry_at and task.retry_at > time.time():
                            continue
                        self._start_task(task)
                        started = True
                self._measure_speed(now)
                self._emit_stats()
                timeout = 1.0
                if not started:
                    upcoming = [
                        t.retry_at
                        for t in self._tasks
                        if t.status == TaskStatus.WAITING and not t.paused and t.retry_at > time.time()
                    ]
                    if upcoming:
                        timeout = max(0.05, min(1.0, min(upcoming) - time.time()))
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=timeout)
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Планировщик очереди упал")
        finally:
            log.debug("Планировщик очереди остановлен")

    def _measure_speed(self, now: float) -> None:
        downloaded = sum(t.progress for t in self._tasks if t.status == TaskStatus.DOWNLOADING)
        elapsed = now - self._last_measure
        if elapsed >= 0.5:
            instant = max(0.0, (downloaded - self._last_bytes) / elapsed)
            if instant <= 0 and self._running:
                instant = sum(t.speed for t in self._tasks if t.status == TaskStatus.DOWNLOADING)
            self._measured_speed = instant
            self._last_bytes = downloaded
            self._last_measure = now

    def _start_task(self, task: QueueTask) -> None:
        if task.track_id in self._running:
            return
        task.status = TaskStatus.DOWNLOADING
        task.paused = False
        task.started_at = task.started_at or time.time()
        task.control = TaskControl()
        task.error = ""
        task.note = ""
        task.attempts += 1
        self._emit(QueueEvent.TASK_UPDATED, task, stats=True)
        runner = asyncio.create_task(self._run_task(task), name=f"download:{task.track_id}")
        self._running[task.track_id] = runner

        def _done(_: asyncio.Task[None]) -> None:
            self._running.pop(task.track_id, None)
            if task.remove_after:
                self._remove(task)
            self._wake.set()

        runner.add_done_callback(_done)

    async def _run_task(self, task: QueueTask) -> None:
        def progress(downloaded: int, total: int, speed: float) -> None:
            task.progress = downloaded
            task.total = max(total, downloaded)
            task.speed = speed
            self._emit(QueueEvent.TASK_UPDATED, task)

        quality = task.quality_override or self.config.quality
        try:
            result = await self.downloader.download(task.track, quality, task.control, progress)
        except PausedByUser:
            task.speed = 0.0
            if not task.control.is_paused and not task.paused:
                # Пользователь успел возобновить задачу, пока сигнал паузы
                # обрабатывался. Не оставляем её в паузе — запускаем заново.
                task.status = TaskStatus.WAITING
                task.retry_at = 0.0
            else:
                task.paused = True
                if task.status != TaskStatus.CANCELLED:
                    task.status = TaskStatus.PAUSED
            self._emit(QueueEvent.TASK_UPDATED, task, stats=True)
            self._wake.set()
            return
        except CancelledByUser:
            task.speed = 0.0
            task.status = TaskStatus.CANCELLED
            task.finished_at = time.time()
            self._emit(QueueEvent.TASK_UPDATED, task, stats=True)
            return
        except AuthExpiredError as exc:
            task.speed = 0.0
            task.status = TaskStatus.ERROR
            task.error = exc.message
            task.finished_at = time.time()
            self._emit(QueueEvent.TASK_UPDATED, task, stats=True)
            return
        except asyncio.CancelledError:
            raise
        except UserError as exc:
            self._handle_failure(task, exc)
            return
        except Exception as exc:
            log.exception("Неожиданная ошибка загрузки трека %s", task.track_id)
            self._handle_failure(task, translate_api_error(exc))
            return
        self._apply_result(task, result)

    def _handle_failure(self, task: QueueTask, error: UserError) -> None:
        task.speed = 0.0
        task.error = error.message
        retry_delay = 0.0
        transient = isinstance(error, DownloadTransientError) or error.transient
        if isinstance(error, RateLimitedError):
            retry_delay = max(retry_delay, float(getattr(error, "retry_after", 0) or 0))
        if transient:
            retry_delay = max(retry_delay, min(30.0, 2.0 * (2 ** max(0, task.attempts - 1))))
        if task.control.is_cancelled():
            task.status = TaskStatus.CANCELLED
            task.finished_at = time.time()
            self._emit(QueueEvent.TASK_UPDATED, task, stats=True)
            return
        if transient and task.attempts < task.max_attempts:
            task.status = TaskStatus.WAITING
            task.retry_at = time.time() + retry_delay
            task.note = (
                f"Повтор через {int(retry_delay)} с "
                f"(попытка {task.attempts + 1} из {task.max_attempts})"
            )
            log.info(
                "Трек %s: временная ошибка, повтор через %.1f с: %s",
                task.track_id,
                retry_delay,
                error.message,
            )
            self._emit(QueueEvent.TASK_UPDATED, task, stats=True)
            self._wake.set()
            return
        task.status = TaskStatus.ERROR
        task.finished_at = time.time()
        self._emit(QueueEvent.TASK_UPDATED, task, stats=True)

    def _apply_result(self, task: QueueTask, result: DownloadResult) -> None:
        task.speed = 0.0
        task.quality = result.quality
        task.note = result.note
        task.preview = result.preview
        task.path = result.path
        task.size = result.size
        task.finished_at = time.time()
        if result.status == "done":
            task.status = TaskStatus.DONE
            task.progress = task.total = max(result.size, task.progress)
        elif result.status == "skipped":
            task.status = TaskStatus.SKIPPED
            task.progress = task.total = result.size
        elif result.status == "unavailable":
            task.status = TaskStatus.UNAVAILABLE
            task.error = result.note or "Трек недоступен."
        else:
            task.status = TaskStatus.ERROR
            task.error = result.note or "Не удалось скачать трек."
        self._emit(QueueEvent.TASK_UPDATED, task, stats=True)
