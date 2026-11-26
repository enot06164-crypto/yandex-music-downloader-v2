"""Замеры производительности: старт, память на 10k треках, таблица на 50k строк.

Запуск: .venv/bin/python scripts/bench.py
Не является частью приложения и не требует сети.
"""

from __future__ import annotations

import asyncio
import gc
import os
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault(
    "QT_LOGGING_RULES", "qt.network.*=false;qt.qpa.*=false;qt.gui.*=false"
)
_ROOT = Path(tempfile.mkdtemp(prefix="ymbench-"))
os.environ["XDG_CONFIG_HOME"] = str(_ROOT / "config")
os.environ["XDG_DATA_HOME"] = str(_ROOT / "data")
os.environ["XDG_STATE_HOME"] = str(_ROOT / "state")
_PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_PROJECT))

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication, QTableView

from ymdownloader.auth import TokenData
from ymdownloader.config import Config
from ymdownloader.context import AppContext
from ymdownloader.models import AccountInfo, Section, SourceResult, TrackData
from ymdownloader.sources import Source
from ymdownloader.ui import icons, theme
from ymdownloader.ui.covers import CoverProvider
from ymdownloader.ui.main_window import MainWindow, NavEntry
from ymdownloader.ui.source_page import SourcePage
from ymdownloader.ui.track_model import TrackTableModel


def rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def make_tracks(count: int, start: int = 0) -> list[TrackData]:
    return [
        TrackData(
            id=str(start + index),
            title=f"Трек номер {start + index}",
            artists=f"Исполнитель {(start + index) % 97}",
            album=f"Альбом {(start + index) % 211}",
            album_artist=f"Исполнитель {(start + index) % 97}",
            cover_uri=f"avatars.yandex.net/get-music-content/1/{start + index}/%%",
            duration_ms=120_000 + (start + index) % 400_000,
            year=1990 + (start + index) % 35,
            genre="Pop",
            isrc=f"RUTEST{start + index:08d}",
            num=(start + index) % 20 + 1,
            track_total=20,
            disc=1,
            disc_total=1,
        )
        for index in range(count)
    ]


class FakeSource(Source):
    cache_key = None

    def __init__(self, result: SourceResult) -> None:
        self.result = result

    async def fetch(self) -> SourceResult:
        return self.result


def build_context(*, authenticated: bool = False) -> AppContext:
    config = Config(download_dir=str(_ROOT / "music")).normalize()
    ctx = AppContext(config)
    if authenticated:
        ctx.token = TokenData(access_token="bench", expires_in=3600)
        ctx.account = AccountInfo(uid=1, login="bench", display_name="Bench", has_plus=True)
    ctx.api = None
    return ctx


def bench_cold_start(runs: int = 3) -> tuple[float, float]:
    probe = _PROJECT / "scripts" / "_startup_probe.py"
    times: list[float] = []
    rss: list[float] = []
    for _ in range(runs):
        proc = subprocess.run(
            [sys.executable, str(probe)], capture_output=True, text=True, timeout=120
        )
        if proc.returncode != 0:
            raise SystemExit(f"probe failed:\n{proc.stdout}\n{proc.stderr}")
        values = dict(
            line.split("=", 1) for line in proc.stdout.splitlines() if "=" in line
        )
        times.append(float(values["cold_start_ms"]))
        rss.append(float(values["rss_mb"]))
    print(
        f"startup: холодный старт до показа окна, медиана {statistics.median(times):.0f} ms "
        f"(runs: {', '.join(f'{t:.0f}' for t in times)}), RSS {max(rss):.1f} MB"
    )
    return statistics.median(times), max(rss)


async def load_large_page(
    window: MainWindow, ctx: AppContext, tracks: list[TrackData]
) -> SourcePage:
    result = SourceResult(
        title="Большая коллекция",
        subtitle=f"{len(tracks)} треков",
        sections=[Section(key="tracks", title="Треки", kind="tracks", tracks=tracks)],
    )

    def factory() -> SourcePage:
        return SourcePage(ctx, window.covers, FakeSource(result))

    app = QApplication.instance()
    window._navigate(NavEntry("bench", "Большая коллекция", "likes", False, factory))
    app.processEvents()
    deadline = time.monotonic() + 30
    page = window._current_page
    while time.monotonic() < deadline:
        page = window._current_page
        if (
            isinstance(page, SourcePage)
            and page.collection is not None
            and page.collection._models
        ):
            break
        app.processEvents()
        await asyncio.sleep(0.01)
    assert isinstance(page, SourcePage) and page.collection is not None
    return page


def bench_large_page() -> None:
    ctx = build_context()
    window = MainWindow(ctx)
    window.resize(1180, 760)
    window.show()
    app = QApplication.instance()
    app.processEvents()

    async def scenario() -> SourcePage:
        tracks = make_tracks(10_000)
        t0 = time.perf_counter()
        page = await load_large_page(window, ctx, tracks)
        elapsed = time.perf_counter() - t0
        print(f"memory: 10k треков на странице = {elapsed:.2f} s")
        print(f"memory: RSS с 10k треков в UI = {rss_mb():.1f} MB")

        table = page.collection.tables()[0]
        scroll = table.verticalScrollBar()
        samples: list[float] = []
        for _ in range(40):
            step = time.perf_counter()
            scroll.setValue(scroll.value() + 400)
            app.processEvents()
            samples.append((time.perf_counter() - step) * 1000)
        print(
            f"memory: скролл 10k в UI, медиана {statistics.median(samples):.1f} ms, "
            f"max {max(samples):.1f} ms"
        )
        return page

    page = asyncio.run(scenario())
    assert page.collection is not None
    assert page.collection._models[0].rowCount() == 10_000
    window.hide()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    ctx.cache.close()
    gc.collect()


def bench_table_50k() -> None:
    app = QApplication.instance()
    ctx = build_context()
    covers = CoverProvider(ctx.cover_store)
    model = TrackTableModel(ctx.queue, ctx.cache, covers)
    view = QTableView()
    view.setModel(model)
    view.resize(1100, 700)
    view.show()
    tracks = make_tracks(50_000)
    t0 = time.perf_counter()
    model.set_tracks(tracks)
    app.processEvents()
    print(f"table: 50k строк, set_tracks + первый layout = {time.perf_counter() - t0:.2f} s")

    t0 = time.perf_counter()
    for row in range(0, 50_000, 50):
        for col in range(model.columnCount()):
            model.data(model.index(row, col), Qt.ItemDataRole.DisplayRole)
    cells = 1000 * model.columnCount()
    print(
        f"table: {cells} вызовов data() = {(time.perf_counter() - t0) * 1000:.1f} ms"
    )

    scroll = view.verticalScrollBar()
    samples: list[float] = []
    for _ in range(60):
        t0 = time.perf_counter()
        scroll.setValue(scroll.value() + 800)
        app.processEvents()
        samples.append((time.perf_counter() - t0) * 1000)
    ordered = sorted(samples)
    print(
        f"table: скролл 50k, медиана {statistics.median(samples):.1f} ms, "
        f"p95 {ordered[int(len(ordered) * 0.95) - 1]:.1f} ms, max {max(samples):.1f} ms"
    )
    print(f"table: RSS после 50k = {rss_mb():.1f} MB")

    view.hide()
    view.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    ctx.cache.close()


def main() -> None:
    app = QApplication.instance() or QApplication(sys.argv)
    icons.clear_cache()
    theme.apply_theme(app, "dark")

    bench_cold_start()
    print(f"startup: RSS процесса бенчмарка после импорта = {rss_mb():.1f} MB")
    bench_large_page()
    bench_table_50k()


if __name__ == "__main__":
    main()
