"""Очередь: дедупликация, параллельность, пауза, отмена и повторы."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path

import pytest
import pytest_asyncio

from ymdownloader.cache import Cache
from ymdownloader.config import Config
from ymdownloader.downloader import DownloadResult
from ymdownloader.errors import DownloadTransientError, PausedByUser, RateLimitedError
from ymdownloader.models import TrackData
from ymdownloader.queue import (
    QueueManager,
    QueueTask,
    TaskControl,
    TaskStatus,
)


class SlowDownloader:
    def __init__(self, delay: float = 0.02, steps: int = 5):
        self.delay = delay
        self.steps = steps
        self.calls = 0
        self.active = 0
        self.max_active = 0
        self.started: list[str] = []

    async def download(self, track, quality, control, progress):
        self.calls += 1
        self.started.append(track.id)
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            for step in range(self.steps):
                control.check()
                await asyncio.sleep(self.delay)
                progress(step + 1, self.steps, 0.0)
            return DownloadResult(
                status="done",
                path=Path("/tmp") / f"{track.id}.mp3",
                quality="MP3 · 320 кбит/с",
                size=100,
            )
        finally:
            self.active -= 1


async def wait_until(predicate, timeout: float = 5.0, message: str = "условие не выполнено") -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError(message)


@pytest.fixture
def cache(tmp_path: Path) -> Cache:
    store = Cache(tmp_path / "db.sqlite")
    yield store
    store.close()


@pytest_asyncio.fixture
async def queue(config: Config, cache: Cache):
    downloader = SlowDownloader()
    manager = QueueManager(downloader, config, cache)
    manager.start()
    try:
        yield manager, downloader
    finally:
        await manager.stop()


def _tracks(count: int) -> list[TrackData]:
    return [
        TrackData(
            id=str(1000 + index),
            title=f"Трек {index}",
            artists="Исполнитель",
            album="Альбом",
            duration_ms=180_000 + index * 1000,
        )
        for index in range(count)
    ]


def test_dedup_by_track_id_and_content(queue, track: TrackData) -> None:
    manager, _ = queue
    assert manager.add_tracks([track, track]) == 1
    assert manager.task_count() == 1

    same_content = TrackData(
        id="other-id",
        title=track.title,
        artists=track.artists,
        album="Другой альбом",
        duration_ms=track.duration_ms + 500,
    )
    assert manager.add_tracks([same_content]) == 0
    assert manager.task_count() == 1

    different = TrackData(
        id="third-id",
        title=track.title,
        artists=track.artists,
        duration_ms=track.duration_ms + 5000,
    )
    assert manager.add_tracks([different]) == 1
    assert manager.task_count() == 2


@pytest.mark.asyncio
async def test_parallel_limit(queue, config: Config) -> None:
    manager, downloader = queue
    downloader.delay = 0.03
    downloader.steps = 3
    config.parallel = 2

    assert manager.add_tracks(_tracks(6)) == 6
    await wait_until(lambda: manager.stats().done == 6)
    assert downloader.max_active == 2
    assert manager.stats().done == 6


@pytest.mark.asyncio
async def test_parallel_change_at_runtime(queue, config: Config) -> None:
    manager, downloader = queue
    downloader.delay = 0.03
    downloader.steps = 4
    config.parallel = 1

    manager.add_tracks(_tracks(4))
    await wait_until(lambda: manager.stats().downloading == 1)
    config.parallel = 4
    manager.wake()
    await wait_until(lambda: manager.stats().done == 4, timeout=8)
    assert downloader.max_active >= 2


@pytest.mark.asyncio
async def test_pause_and_resume_single_task(queue, track: TrackData) -> None:
    manager, downloader = queue
    downloader.delay = 0.01
    downloader.steps = 100
    manager.add_tracks([track])

    await wait_until(lambda: (task := manager.get(track.id)) and task.status == TaskStatus.DOWNLOADING)
    manager.pause_task(track.id)
    await wait_until(lambda: manager.get(track.id).status == TaskStatus.PAUSED)
    assert manager.get(track.id).paused is True
    assert downloader.calls == 1

    manager.resume_task(track.id)
    await wait_until(lambda: manager.get(track.id).status == TaskStatus.DONE, timeout=8)
    assert downloader.calls >= 2


def test_resume_downloading_task_that_is_already_paused(queue, track: TrackData) -> None:
    manager, _ = queue
    task = QueueTask(track=track, status=TaskStatus.DOWNLOADING, paused=True)
    task.control.pause()
    manager._tasks.append(task)
    manager._by_id[track.id] = task

    manager.resume_task(track.id)

    assert task.status == TaskStatus.DOWNLOADING
    assert task.paused is False
    assert task.control.is_paused is False


def test_resume_paused_waiting_task(queue, track: TrackData) -> None:
    manager, _ = queue
    task = QueueTask(track=track, status=TaskStatus.PAUSED, paused=True)
    task.retry_at = time.time() + 60
    manager._tasks.append(task)
    manager._by_id[track.id] = task

    manager.resume_task(track.id)

    assert task.status == TaskStatus.WAITING
    assert task.paused is False
    assert task.retry_at == 0.0


@pytest.mark.asyncio
async def test_pause_all_and_resume_all(queue, track: TrackData) -> None:
    manager, downloader = queue
    downloader.delay = 0.01
    downloader.steps = 100
    manager.add_tracks([track, _tracks(1)[0]])

    # Задачи ещё WAITING — пауза всех должна перевести их в PAUSED.
    manager.pause_all()
    assert manager.is_paused_all()
    assert manager.stats().paused == 2

    manager.resume_all()
    await wait_until(lambda: manager.stats().done == 2, timeout=8)


@pytest.mark.asyncio
async def test_cancel_task_and_remove(queue, track: TrackData) -> None:
    manager, downloader = queue
    downloader.delay = 0.01
    downloader.steps = 100
    manager.add_tracks([track])
    await wait_until(lambda: manager.get(track.id).status == TaskStatus.DOWNLOADING)

    manager.cancel_task(track.id)
    await wait_until(lambda: manager.get(track.id).status == TaskStatus.CANCELLED)
    assert manager.stats().cancelled == 1

    manager.retry_task(track.id)
    await wait_until(lambda: manager.get(track.id).status == TaskStatus.DOWNLOADING)
    manager.remove_task(track.id)
    await wait_until(lambda: manager.get(track.id) is None)
    assert manager.task_count() == 0


def test_cancel_waiting_task_is_immediate(queue, track: TrackData) -> None:
    manager, _ = queue
    manager.add_tracks([track])
    manager.cancel_task(track.id)
    assert manager.get(track.id).status == TaskStatus.CANCELLED


def test_retry_backoff_and_limit(queue, track: TrackData) -> None:
    manager, _ = queue
    task = QueueTask(track=track, status=TaskStatus.DOWNLOADING, attempts=1)
    manager._handle_failure(task, DownloadTransientError("обрыв"))
    assert task.status == TaskStatus.WAITING
    assert task.retry_at > time.time() + 1.5
    assert "попытка 2 из 3" in task.note

    task.attempts = 3
    manager._handle_failure(task, DownloadTransientError("обрыв"))
    assert task.status == TaskStatus.ERROR
    assert task.finished_at > 0


def test_rate_limit_retry_after(queue, track: TrackData) -> None:
    manager, _ = queue
    task = QueueTask(track=track, status=TaskStatus.DOWNLOADING, attempts=1)
    manager._handle_failure(task, RateLimitedError(retry_after=9))
    assert task.status == TaskStatus.WAITING
    assert task.retry_at - time.time() >= 8.5


def test_auth_error_is_not_retried(queue, track: TrackData) -> None:
    from ymdownloader.errors import AuthExpiredError

    manager, _ = queue
    task = QueueTask(track=track, status=TaskStatus.DOWNLOADING, attempts=1)
    manager._handle_failure(task, AuthExpiredError())
    assert task.status == TaskStatus.ERROR


@pytest.mark.asyncio
async def test_finished_task_can_be_reenqueued(queue, track: TrackData) -> None:
    manager, downloader = queue
    downloader.delay = 0
    downloader.steps = 1
    manager.add_tracks([track])
    await wait_until(lambda: manager.get(track.id).status == TaskStatus.DONE)

    assert manager.add_tracks([track]) == 0
    assert manager.get(track.id).status == TaskStatus.DONE

    assert manager.add_tracks([track], allow_finished=True) == 0
    assert manager.get(track.id).status in (TaskStatus.WAITING, TaskStatus.DOWNLOADING)
    await wait_until(lambda: manager.get(track.id).status == TaskStatus.DONE)
    assert downloader.calls == 2


@pytest.mark.asyncio
async def test_retry_failed_resets_errors(queue, track: TrackData, monkeypatch: pytest.MonkeyPatch) -> None:
    manager, _ = queue
    task = QueueTask(track=track, status=TaskStatus.ERROR, attempts=3, error="сбой")
    manager._tasks.append(task)
    manager._by_id[track.id] = task

    # Не запускаем реальное скачивание — проверяем только сброс состояния.
    monkeypatch.setattr(manager, "_start_task", lambda _task: None)
    assert manager.retry_failed() == 1
    assert task.status == TaskStatus.WAITING
    assert task.attempts == 0
    assert task.error == ""
