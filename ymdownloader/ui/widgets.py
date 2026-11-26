"""Мелкие общие виджеты: обложка, тосты, пустые состояния, прогресс."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .covers import CoverProvider
from .icons import icon


def open_path(path: Path | str) -> bool:
    """Открывает файл или папку штатным проводником ОС (True при успехе)."""
    target = Path(path)
    folder = target if target.is_dir() else target.parent
    try:
        if sys.platform.startswith("win"):
            os.startfile(folder)  # type: ignore[attr-defined]  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(
                ["open", str(folder)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        else:
            subprocess.Popen(
                ["xdg-open", str(folder)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
        return True
    except (OSError, AttributeError):
        return False


def hline(parent: QWidget | None = None) -> QFrame:
    line = QFrame(parent)
    line.setObjectName("HLine")
    line.setFixedHeight(1)
    line.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
    return line


def elide(text: str, widget: QWidget, width: int | None = None) -> str:
    metrics = QFontMetrics(widget.font())
    return metrics.elidedText(
        text or "",
        Qt.TextElideMode.ElideRight,
        width if width is not None else max(40, widget.width() - 8),
    )


def make_button(
    text: str,
    icon_name: str | None = None,
    *,
    accent: bool = False,
    flat: bool = False,
    danger: bool = False,
    tooltip: str = "",
    parent: QWidget | None = None,
) -> QPushButton:
    button = QPushButton(text, parent)
    if accent:
        button.setProperty("accent", True)
    if flat:
        button.setProperty("flat", True)
    if danger:
        button.setProperty("danger", True)
    if icon_name:
        color = None
        if accent:
            color = theme.current_colors()["accent_text"]
        elif danger:
            color = theme.current_colors()["danger"]
        button.setIcon(icon(icon_name, color, 15))
        button.setIconSize(QSize(15, 15))
    if tooltip:
        button.setToolTip(tooltip)
    button.setAccessibleName(text)
    if tooltip:
        button.setAccessibleDescription(tooltip)
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
    return button


def icon_button(
    icon_name: str,
    tooltip: str = "",
    *,
    size: int = 18,
    button_size: int = 32,
    object_name: str = "IconButton",
    parent: QWidget | None = None,
) -> QPushButton:
    button = QPushButton(parent)
    button.setObjectName(object_name)
    button.setIcon(icon(icon_name, theme.current_colors()["muted"], size))
    button.setIconSize(QSize(size, size))
    button.setFixedSize(button_size, button_size)
    if tooltip:
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
    button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
    button.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
    return button


class CoverLabel(QLabel):
    """Обложка фиксированного размера с плавной заменой после загрузки."""

    def __init__(
        self,
        provider: CoverProvider,
        size: QSize = QSize(48, 48),
        api_size: str = "200x200",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.provider = provider
        self.api_size = api_size
        self._uri: str | None = None
        self.setFixedSize(size)
        self.setScaledContents(False)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.provider.loaded.connect(self._on_loaded)

    def set_cover(self, uri: str | None, api_size: str | None = None) -> None:
        if api_size:
            self.api_size = api_size
        if uri == self._uri:
            return
        self._uri = uri
        self._update_pixmap()

    def _on_loaded(self, uri: str, size: str) -> None:
        if uri == self._uri and size == self.api_size:
            self._update_pixmap()

    def _update_pixmap(self) -> None:
        pixmap = self.provider.pixmap(self._uri, self.api_size)
        if pixmap.isNull():
            self.clear()
            return
        target = self.size()
        scaled = pixmap.scaled(
            target,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        x = max(0, (scaled.width() - target.width()) // 2)
        y = max(0, (scaled.height() - target.height()) // 2)
        self.setPixmap(scaled.copy(x, y, target.width(), target.height()))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_pixmap()


class Toast(QFrame):
    """Всплывающее уведомление в правом нижнем углу окна."""

    _LEVELS = {
        "info": ("info", "accent"),
        "success": ("check", "success"),
        "warning": ("info", "warning"),
        "error": ("cancel", "danger"),
    }

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("Toast")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setMaximumWidth(460)
        self.setMinimumWidth(260)
        self.setProperty("level", "info")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(13, 10, 15, 10)
        layout.setSpacing(10)
        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(20, 20)
        layout.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignTop)
        self.text_label = QLabel(self)
        self.text_label.setWordWrap(True)
        self.text_label.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)
        layout.addWidget(self.text_label, 1)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self._queue: list[tuple[str, str, str]] = []
        self._effect: QGraphicsOpacityEffect | None = None
        self._animation: QPropertyAnimation | None = None
        self.hide()

    def show_message(self, text: str, level: str = "info", timeout: int = 5000) -> None:
        if not text:
            return
        if self.isVisible():
            self._queue.append((text, level, timeout))
            if len(self._queue) > 4:
                self._queue.pop(0)
            return
        self._present(text, level, timeout)

    def _present(self, text: str, level: str, timeout: int) -> None:
        c = theme.current_colors()
        icon_name, color_key = self._LEVELS.get(level, self._LEVELS["info"])
        self.setProperty("level", level if level in self._LEVELS else "info")
        self.icon_label.setPixmap(icon(icon_name, c[color_key], 20).pixmap(20, 20))
        self.text_label.setText(text)
        self.style().unpolish(self)
        self.style().polish(self)
        self.adjustSize()
        self.setFixedWidth(min(460, max(280, self.sizeHint().width())))
        self.reposition()
        self.show()
        self.raise_()
        if self._effect is None:
            self._effect = QGraphicsOpacityEffect(self)
            self.setGraphicsEffect(self._effect)
        if self._animation is None:
            self._animation = QPropertyAnimation(self._effect, b"opacity", self)
            self._animation.setDuration(160)
            self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._animation.stop()
        self._animation.setStartValue(0.0)
        self._animation.setEndValue(1.0)
        self._animation.start()
        self._timer.start(timeout)

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        if self._queue and not self.isVisible():
            text, level, timeout = self._queue.pop(0)
            QTimer.singleShot(120, lambda: self._present(text, level, timeout))

    def reposition(self) -> None:
        parent = self.parentWidget()
        if parent is None:
            return
        offset = getattr(parent, "toast_offset", 90)
        x = parent.width() - self.width() - 22
        y = parent.height() - self.height() - offset
        self.move(max(12, x), max(12, y))


class EmptyState(QWidget):
    def __init__(
        self,
        title: str,
        text: str = "",
        icon_name: str = "music",
        parent: QWidget | None = None,
        *,
        kicker: str = "ПУСТО / 00",
    ):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 52, 24, 52)
        layout.setSpacing(12)
        layout.addStretch(1)
        c = theme.current_colors()
        icon_frame = QFrame(self)
        icon_frame.setObjectName("EmptyIcon")
        icon_frame.setFixedSize(80, 80)
        icon_layout = QVBoxLayout(icon_frame)
        icon_layout.setContentsMargins(0, 0, 0, 0)
        icon_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_label = QLabel(icon_frame)
        icon_label.setPixmap(icon(icon_name, c["accent_deep"], 34).pixmap(34, 34))
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_layout.addWidget(icon_label)
        layout.addWidget(icon_frame, 0, Qt.AlignmentFlag.AlignHCenter)
        kicker_label = QLabel(kicker, self)
        kicker_label.setObjectName("WelcomeEyebrow")
        kicker_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(kicker_label)
        self.title_label = QLabel(title, self)
        self.title_label.setObjectName("ShowcaseTitle")
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.title_label)
        self.text_label = QLabel(text, self)
        self.text_label.setObjectName("Muted")
        self.text_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text_label.setWordWrap(True)
        self.text_label.setFixedWidth(500)
        self.text_label.setMinimumHeight(self._wrapped_height(500))
        layout.addWidget(self.text_label, 0, Qt.AlignmentFlag.AlignHCenter)
        self.buttons_row = QHBoxLayout()
        self.buttons_row.setSpacing(8)
        self.buttons_row.addStretch(1)
        self.buttons_row.addStretch(1)
        layout.addLayout(self.buttons_row)
        layout.addStretch(1)

    def add_button(self, button: QPushButton) -> None:
        self.buttons_row.insertWidget(self.buttons_row.count() - 1, button)

    def _wrapped_height(self, width: int) -> int:
        height = self.text_label.heightForWidth(width)
        if height <= 0:
            height = self.text_label.sizeHint().height()
        return max(height, self.text_label.fontMetrics().height())

    def set_text(self, title: str, text: str = "") -> None:
        self.title_label.setText(title)
        self.text_label.setText(text)
        self.text_label.setMinimumHeight(self._wrapped_height(500))


class ProgressDelegate(QStyledItemDelegate):
    """Полоса прогресса в таблице очереди — плоская линейка."""

    def paint(self, painter: QPainter, option, index) -> None:
        percent = float(index.data(Qt.ItemDataRole.UserRole) or 0.0)
        text = index.data(Qt.ItemDataRole.DisplayRole) or ""
        c = theme.current_colors()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        rect = QRectF(option.rect).adjusted(6, 16, -6, -16)
        height = max(6.0, rect.height())
        bar = QRectF(rect.left(), rect.center().y() - height / 2, rect.width(), height)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(c["panel3"]))
        painter.drawRect(bar)
        if percent > 0:
            fill = QRectF(bar)
            fill.setWidth(max(2.0, bar.width() * min(100.0, percent) / 100.0))
            painter.setBrush(QColor(c["accent"]))
            painter.drawRect(fill)
        painter.setPen(QColor(c["text"]))
        font = theme.mono_font(8.5, QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.drawText(
            option.rect.adjusted(6, 0, -6, 0),
            Qt.AlignmentFlag.AlignCenter,
            str(text),
        )
        painter.restore()
