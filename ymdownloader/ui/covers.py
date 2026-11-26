"""Обложки в интерфейсе: память (LRU 150), диск, сеть."""

from __future__ import annotations

import hashlib
import time
from collections import OrderedDict
from typing import Iterable

from PySide6.QtCore import QObject, QRectF, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest

from ..covers import CoverStore
from ..models import cover_url
from . import theme

MEMORY_LIMIT = 150


class CoverProvider(QObject):
    loaded = Signal(str, str)

    def __init__(self, store: CoverStore, parent: QObject | None = None):
        super().__init__(parent)
        self.store = store
        self._memory: OrderedDict[tuple[str, str], QPixmap] = OrderedDict()
        self._placeholders: dict[tuple[str, str, str], QPixmap] = {}
        self._pending: dict[tuple[str, str], object] = {}
        self._failed: dict[tuple[str, str], float] = {}
        self._disk_miss: set[tuple[str, str]] = set()
        self._manager = QNetworkAccessManager(self)
        self._manager.finished.connect(self._on_finished)

    # ------------------------------------------------------------------ public
    def pixmap(self, uri: str | None, size: str = "200x200") -> QPixmap:
        """Возвращает обложку из памяти/диска, запускает загрузку при промахе."""
        if not uri:
            return self._placeholder_not_found("", size)
        key = (uri, size)
        pixmap = self._memory.get(key)
        if pixmap is not None:
            self._memory.move_to_end(key)
            return pixmap
        if key not in self._disk_miss:
            data = self.store.read(uri, size)
            if data:
                pixmap = QPixmap()
                if pixmap.loadFromData(data):
                    pixmap = _rounded(pixmap, max(2, min(4, pixmap.width() // 50)))
                    self._remember(key, pixmap)
                    return pixmap
                self._disk_miss.add(key)
            else:
                self._disk_miss.add(key)
        self._request(uri, size)
        # После сетевого запроса проверяем, загрузилась ли обложка
        pixmap = self._memory.get(key)
        if pixmap is not None:
            self._memory.move_to_end(key)
            return pixmap
        return self._placeholder_not_found(uri, size)

    def cached(self, uri: str | None, size: str = "200x200") -> QPixmap | None:
        if not uri:
            return None
        key = (uri, size)
        pixmap = self._memory.get(key)
        if pixmap is not None:
            self._memory.move_to_end(key)
        return pixmap

    def placeholder(self, seed: str, size: str = "200x200") -> QPixmap:
        theme_name = theme.current_colors().get("name", "dark")
        key = (seed, size, theme_name)
        cached = self._placeholders.get(key)
        if cached is not None:
            return cached
        try:
            w, h = (int(x) for x in size.lower().split("x", 1))
        except (ValueError, TypeError):
            w = h = 200
        w = max(32, min(w, 800))
        h = max(32, min(h, 800))
        digest = hashlib.sha1((seed or "empty").encode("utf-8")).digest()
        hue = (8 + digest[0] % 44) if digest[0] % 4 else (164 + digest[1] % 24)
        if theme_name == "light":
            base = QColor.fromHsv(hue, 20 + digest[1] % 14, 232 + digest[2] % 16)
            band = QColor.fromHsv(hue, 26, 214)
            disc = QColor.fromHsv(hue, 38, 78)
            label = QColor.fromHsv((hue + 12) % 360, 62, 196)
            caption = QColor(26, 23, 18, 120)
        else:
            base = QColor.fromHsv(hue, 24 + digest[1] % 12, 54 + digest[2] % 10)
            band = QColor.fromHsv(hue, 30, 40)
            disc = QColor.fromHsv(hue, 26, 17)
            label = QColor.fromHsv((hue + 12) % 360, 58, 150)
            caption = QColor(242, 237, 227, 110)
        pixmap = QPixmap(w, h)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, w, h), max(2, min(4, w // 32)), max(2, min(4, h // 32)))
        painter.fillPath(path, base)
        painter.setClipPath(path)

        # Правая полоса конверта
        painter.fillRect(QRectF(w * 0.68, 0, w * 0.32, h), band)

        # Пластинка
        side = min(w, h) * 0.62
        disc_rect = QRectF((w - side) / 2, (h - side) / 2, side, side)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(disc)
        painter.drawEllipse(disc_rect)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(255, 255, 255, 22 if theme_name != "light" else 90), 1))
        for factor in (0.82, 0.68, 0.54):
            groove = side * factor
            painter.drawEllipse(
                QRectF((w - groove) / 2, (h - groove) / 2, groove, groove)
            )

        label_side = side * 0.3
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(label)
        painter.drawEllipse(
            QRectF(
                (w - label_side) / 2,
                (h - label_side) / 2,
                label_side,
                label_side,
            )
        )
        painter.setBrush(base)
        hole = max(2.0, side * 0.035)
        painter.drawEllipse(
            QRectF((w - hole) / 2, (h - hole) / 2, hole, hole)
        )

        # Каталожная подпись — только на крупных обложках
        if w >= 120 and h >= 120:
            from PySide6.QtGui import QFont

            font = QFont("Noto Sans Mono")
            font.setPixelSize(max(7, int(min(w, h) * 0.045)))
            font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.6)
            painter.setFont(font)
            painter.setPen(caption)
            code = f"YM–{digest[0]:02X}{digest[1]:02X}"
            painter.drawText(
                QRectF(w * 0.06, h * 0.86, w * 0.7, h * 0.1),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                code,
            )
        painter.end()
        self._placeholders[key] = pixmap
        return pixmap

    def _placeholder_not_found(self, seed: str, size: str = "200x200") -> QPixmap:
        """Красивый заполнитель вместо надписи «Не найдено».

        Подпись нечитаема в миниатюрах и обрезается в крупных обложках,
        поэтому используем тот же градиент с нотой, что и для пустых обложек.
        """
        return self.placeholder(seed, size)

    def prefetch(self, uris: Iterable[str | None], size: str = "200x200") -> None:
        for uri in uris:
            if uri:
                self.pixmap(uri, size)

    def clear_memory(self) -> None:
        self._memory.clear()
        self._placeholders.clear()
        self._disk_miss.clear()

    # ------------------------------------------------------------------ internals
    def _remember(self, key: tuple[str, str], pixmap: QPixmap) -> None:
        self._memory[key] = pixmap
        self._memory.move_to_end(key)
        while len(self._memory) > MEMORY_LIMIT:
            self._memory.popitem(last=False)

    def _request(self, uri: str, size: str) -> None:
        key = (uri, size)
        if key in self._pending:
            return
        failed_at = self._failed.get(key)
        if failed_at and time.time() - failed_at < 600:
            return
        url = cover_url(uri, size)
        if not url:
            return
        request = QNetworkRequest(QUrl(url))
        request.setHeader(
            QNetworkRequest.KnownHeaders.UserAgentHeader,
            "YM Downloader/1.0 (Linux)",
        )
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute,
            QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy,
        )
        reply = self._manager.get(request)
        self._pending[key] = reply
        reply.setProperty("ym_uri", uri)
        reply.setProperty("ym_size", size)
        # Данные читаются в _on_finished по сигналу finished: вызов readAll()
        # сразу после get() всегда возвращал пустой буфер (ответ ещё не пришёл).

    def _on_finished(self, reply) -> None:
        uri = reply.property("ym_uri")
        size = reply.property("ym_size")
        if not isinstance(uri, str) or not isinstance(size, str):
            reply.deleteLater()
            return
        key = (uri, size)
        self._pending.pop(key, None)
        try:
            if reply.error() != reply.NetworkError.NoError:
                self._failed[key] = time.time()
                return
            data = bytes(reply.readAll())
            if not data:
                self._failed[key] = time.time()
                return
            pixmap = QPixmap()
            if not pixmap.loadFromData(data):
                self._failed[key] = time.time()
                return
            self.store.write(uri, data, size)
            pixmap = _rounded(pixmap, max(2, min(4, pixmap.width() // 50)))
            self._remember(key, pixmap)
            self._disk_miss.discard(key)
            self.loaded.emit(uri, size)
        finally:
            reply.deleteLater()


def _rounded(pixmap: QPixmap, radius: int) -> QPixmap:
    if pixmap.isNull():
        return pixmap
    result = QPixmap(pixmap.size())
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, pixmap.width(), pixmap.height()), radius, radius)
    painter.setClipPath(path)
    painter.drawPixmap(0, 0, pixmap)
    painter.end()
    result.setDevicePixelRatio(pixmap.devicePixelRatio())
    return result
