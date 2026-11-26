"""Отрисовка обложек в таблице треков."""

from __future__ import annotations

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication

from ymdownloader.cache import Cache
from ymdownloader.covers import CoverStore
from ymdownloader.models import TrackData
from ymdownloader.ui import theme
from ymdownloader.ui.covers import CoverProvider
from ymdownloader.ui.track_model import (
    COL_COVER,
    COL_STATUS,
    COL_TITLE,
    TrackTableModel,
)
from ymdownloader.ui.track_table import CoverDelegate, TrackTable


class _Queue:
    def add_listener(self, callback) -> None:
        pass

    def remove_listener(self, callback) -> None:
        pass

    def get(self, track_id):
        return None


class _Cache:
    def history_quality_map(self, existing_only: bool = False) -> dict[str, str]:
        return {}


def _png(color: str) -> bytes:
    pixmap = QPixmap(200, 200)
    pixmap.fill(QColor(color))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert pixmap.save(buffer, "PNG")
    return bytes(buffer.data())


def _red_bbox(image: QImage) -> tuple[int, int, int, int] | None:
    points = [
        (x, y)
        for y in range(image.height())
        for x in range(image.width())
        if (color := image.pixelColor(x, y)).red() > 200
        and color.green() < 60
        and color.blue() < 60
    ]
    if not points:
        return None
    return (
        min(p[0] for p in points),
        min(p[1] for p in points),
        max(p[0] for p in points),
        max(p[1] for p in points),
    )


def test_track_cover_is_small_rounded_square(qtbot, tmp_path, qapp) -> None:
    """Обложка рисуется ~40x40 с полями, а не растягивается на всю ячейку."""
    theme.apply_theme(qapp, "dark")
    uri = "avatars.yandex.net/test/%%"
    store = CoverStore(tmp_path)
    store.write(uri, _png("#ff0000"), "200x200")

    model = TrackTableModel(_Queue(), _Cache(), CoverProvider(store))
    table = TrackTable()
    qtbot.addWidget(table)
    table.set_track_model(model)
    model.set_tracks(
        [TrackData(id="1", title="Трек", artists="Исполнитель", cover_uri=uri)]
    )
    table.resize(520, 160)
    table.show()
    QApplication.processEvents()

    assert isinstance(table.itemDelegateForColumn(COL_COVER), CoverDelegate)
    image = table.grab().toImage()
    bbox = _red_bbox(image)
    assert bbox is not None

    x1, y1, x2, y2 = bbox
    width, height = x2 - x1 + 1, y2 - y1 + 1
    assert 34 <= width <= 42, f"ширина обложки {width}px"
    assert 34 <= height <= 42, f"высота обложки {height}px"
    # Углы скруглены: пиксель в углу bbox не должен быть цветом обложки.
    corner = image.pixelColor(x1, y1)
    assert not (corner.red() > 200 and corner.green() < 60 and corner.blue() < 60)


def test_downloaded_status_requires_file_on_disk(tmp_path, qapp) -> None:
    """«Скачан» только если файл из истории реально существует."""
    theme.apply_theme(qapp, "dark")
    cache = Cache(tmp_path / "history.sqlite")
    try:
        existing = tmp_path / "exists.mp3"
        existing.write_bytes(b"x")
        present = TrackData(id="1", title="Есть", artists="Исполнитель", cover_uri="cover-1")
        missing = TrackData(id="2", title="Нет", artists="Исполнитель", cover_uri="cover-2")
        cache.history_add(present, existing, "MP3 · 320 кбит/с", 1)
        cache.history_add(missing, tmp_path / "deleted.mp3", "MP3 · 320 кбит/с", 1)

        store = CoverStore(tmp_path / "covers")
        store.write("cover-1", _png("#ff0000"))
        store.write("cover-2", _png("#00ff00"))
        model = TrackTableModel(_Queue(), cache, CoverProvider(store))
        model.mark_cover_loaded("cover-1")
        model.mark_cover_loaded("cover-2")
        model.set_tracks([present, missing])

        def status(row: int) -> str:
            return model.data(model.index(row, COL_STATUS), Qt.ItemDataRole.DisplayRole)

        assert status(0) == "Скачан"
        assert status(1) == ""
    finally:
        cache.close()


def test_downloaded_status_does_not_require_cover(tmp_path, qapp) -> None:
    """«Скачан» показывается и у трека без обложки.

    Раньше статус требовал одновременно попадания в историю и загрузки
    обложки (track.cover_uri in self._loaded_covers), поэтому у треков без
    cover_uri статус никогда не отображался.
    """
    theme.apply_theme(qapp, "dark")
    cache = Cache(tmp_path / "history.sqlite")
    try:
        existing = tmp_path / "exists.mp3"
        existing.write_bytes(b"x")
        track = TrackData(id="1", title="Трек", artists="Исполнитель")
        assert track.cover_uri is None
        cache.history_add(track, existing, "MP3 · 320 кбит/с", 1)

        model = TrackTableModel(
            _Queue(), cache, CoverProvider(CoverStore(tmp_path / "covers"))
        )
        model.set_tracks([track])
        status = model.data(model.index(0, COL_STATUS), Qt.ItemDataRole.DisplayRole)
        assert status == "Скачан"
    finally:
        cache.close()


def test_columns_fill_wide_table_after_source_model_change(tmp_path, qapp) -> None:
    """При широком окне заголовок и колонки заполняют всю таблицу.

    CollectionView сначала наполняет модель, затем отдаёт её в TrackTable;
    setSourceModel() сбрасывал ширины колонок на 100 px, и список обрывался.
    """
    theme.apply_theme(qapp, "dark")
    model = TrackTableModel(_Queue(), _Cache(), CoverProvider(CoverStore(tmp_path)))
    tracks = [
        TrackData(
            id=str(index),
            title=f"Очень длинное название трека {index}",
            artists="Исполнитель",
            album="Альбом",
            duration_ms=180_000,
        )
        for index in range(5)
    ]
    model.set_tracks(tracks)

    table = TrackTable()
    table.set_track_model(model)
    table.resize(1600, 400)
    table.show()
    QApplication.processEvents()

    header = table.horizontalHeader()
    assert header.length() >= table.viewport().width()
    assert table.columnWidth(COL_TITLE) > 800

    # Обычное обновление списка не должно снова сжимать колонки.
    model.set_tracks(tracks)
    QApplication.processEvents()
    assert header.length() >= table.viewport().width()
    assert table.columnWidth(COL_TITLE) > 800
