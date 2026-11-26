"""Векторные иконки интерфейса (рисуются из SVG, без внешних файлов)."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer

from . import theme

_ICONS: dict[str, tuple[str, bool]] = {
    "likes": (
        '<path d="M20.8 4.6a5.5 5.5 0 0 0-7.8 0L12 5.6l-1-1a5.5 5.5 0 0 0-7.8 7.8l1 1L12 21l7.8-7.6 1-1a5.5 5.5 0 0 0 0-7.8z"/>',
        False,
    ),
    "playlists": (
        '<path d="M4 6h9M4 12h6M4 18h4"/><circle cx="17" cy="17" r="3"/><path d="M20 17V6l-5 1.5"/>',
        False,
    ),
    "podcasts": (
        '<rect x="9" y="3" width="6" height="10" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M8 21h8"/>',
        False,
    ),
    "chart": ('<path d="M5 20V13M12 20V7M19 20V4"/>', False),
    "new": (
        '<path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8L12 3z"/>'
        '<path d="M19 15l.9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15z"/>',
        False,
    ),
    "feed": ('<path d="M3 12h2l2-6 3 12 3-16 3 14 2-4h3"/>', False),
    "search": ('<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>', False),
    "queue": (
        '<path d="M4 6h9M4 12h7M4 18h5"/><path d="M18 4v10M14 10l4 4 4-4"/>',
        False,
    ),
    "settings": (
        '<circle cx="12" cy="12" r="3.2"/>'
        '<path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06'
        "a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4"
        "a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82"
        "A1.65 1.65 0 0 0 3.17 14H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82"
        "l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3"
        'a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83'
        'l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09'
        'a1.65 1.65 0 0 0-1.51 1z"/>',
        False,
    ),
    "back": ('<path d="M15 5l-7 7 7 7"/>', False),
    "forward": ('<path d="M9 5l7 7-7 7"/>', False),
    "download": ('<path d="M12 4v11M7 10l5 5 5-5M4 20h16"/>', False),
    "pause": (
        '<rect x="7" y="5" width="3.4" height="14" rx="1.2"/><rect x="13.6" y="5" width="3.4" height="14" rx="1.2"/>',
        True,
    ),
    "play": (
        '<path d="M8 5.5v13a1 1 0 0 0 1.5.86l10-6.5a1 1 0 0 0 0-1.7l-10-6.5A1 1 0 0 0 8 5.5z"/>',
        True,
    ),
    "cancel": ('<circle cx="12" cy="12" r="8"/><path d="M9 9l6 6M15 9l-6 6"/>', False),
    "retry": ('<path d="M20 12a8 8 0 1 1-2.34-5.66"/><path d="M20 4v5h-5"/>', False),
    "folder": (
        '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7z"/>',
        False,
    ),
    "close": ('<path d="M6 6l12 12M18 6L6 18"/>', False),
    "check": ('<path d="M5 12.5l4.5 4.5L19 7"/>', False),
    "user": ('<circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/>', False),
    "plus": ('<path d="M12 5v14M5 12h14"/>', False),
    "minus": ('<path d="M5 12h14"/>', False),
    "trash": ('<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v6M14 11v6"/>', False),
    "more": (
        '<circle cx="5" cy="12" r="1.7"/><circle cx="12" cy="12" r="1.7"/><circle cx="19" cy="12" r="1.7"/>',
        True,
    ),
    "music": (
        '<path d="M9 18V5l10-2v13"/><circle cx="6.5" cy="18" r="2.5"/><circle cx="16.5" cy="16" r="2.5"/>',
        False,
    ),
    "clock": ('<circle cx="12" cy="12" r="8"/><path d="M12 7v5l3 2"/>', False),
    "info": ('<circle cx="12" cy="12" r="8"/><path d="M12 11v5M12 8h.01"/>', False),
    "lyrics": ('<path d="M5 5h14M5 9h14M5 13h9M5 17h6"/>', False),
    "external": (
        '<path d="M14 4h6v6M20 4l-9 9M19 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h5"/>',
        False,
    ),
    "refresh": ('<path d="M20 12a8 8 0 1 1-2.34-5.66"/><path d="M20 4v5h-5"/>', False),
    "chevron-down": ('<path d="M6 9l6 6 6-6"/>', False),
    "chevron-right": ('<path d="M9 6l6 6-6 6"/>', False),
    "link": (
        '<path d="M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 1 0-5.66-5.66l-1.5 1.5"/>'
        '<path d="M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 1 0 5.66 5.66l1.5-1.5"/>',
        False,
    ),
    "copy": (
        '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/>',
        False,
    ),
    "logout": (
        '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
        False,
    ),
    "star": (
        '<path d="M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1-5.4-2.9-5.4 2.9 1-6.1L3.2 9.5l6.1-.9L12 3z"/>',
        True,
    ),
    "downloads": ('<path d="M4 5h16M4 12h10M4 19h10"/><path d="M18 10v8M15 15l3 3 3-3"/>', False),
    "equalizer": (
        '<path d="M4 18V10M9 18V6M14 18V12M19 18V8"/>',
        False,
    ),
}

_cache: dict[tuple[str, str, int], QIcon] = {}
_logo_cache: dict[tuple[int, str], QPixmap] = {}


def _svg(name: str, color: str) -> str:
    body, filled = _ICONS[name]
    if filled:
        attrs = f'fill="{color}" stroke="none"'
    else:
        attrs = (
            f'fill="none" stroke="{color}" stroke-width="1.55" '
            'stroke-linecap="square" stroke-linejoin="miter"'
        )
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24">'
        f"<g {attrs}>{body}</g></svg>"
    )


def icon(name: str, color: str | None = None, size: int = 20) -> QIcon:
    c = color or theme.current_colors()["text"]
    key = (name, c, size)
    cached = _cache.get(key)
    if cached is not None:
        return cached
    if name not in _ICONS:
        name = "info"
    disabled = theme.current_colors()["faint"]
    result = QIcon()
    for draw_color, mode in ((c, QIcon.Mode.Normal), (disabled, QIcon.Mode.Disabled)):
        renderer = QSvgRenderer(_svg(name, draw_color).encode("utf-8"))
        for scale in (1, 2):
            pixmap = QPixmap(size * scale, size * scale)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            renderer.render(painter, QRectF(0, 0, size * scale, size * scale))
            painter.end()
            pixmap.setDevicePixelRatio(float(scale))
            result.addPixmap(pixmap, mode, QIcon.State.Off)
    _cache[key] = result
    return result


def logo_pixmap(size: int = 36, theme_name: str = "dark", radius: float = 10.0) -> QPixmap:
    """Знак «Фонотека»: бумажный конверт с пластинкой.

    Логотип не зависит от темы: это физический предмет — светлый конверт,
    чёрная пластинка и кирновый пятак. На маленьких размерах остаётся
    узнаваемым силуэтом.
    """
    key = (size, "archive-mark")
    cached = _logo_cache.get(key)
    if cached is not None:
        return cached

    brand = theme.brand_colors()
    paper = QColor(brand["paper"])
    ink = QColor(brand["ink"])
    accent = QColor(brand["accent"])

    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)

    # Конверт
    painter.setBrush(paper)
    painter.drawRect(QRectF(0, 0, size, size))
    border = max(1.0, size * 0.035)
    painter.setPen(QPen(ink, border))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRect(QRectF(border / 2, border / 2, size - border, size - border))

    # Пластинка
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(ink)
    disc = QRectF(size * 0.16, size * 0.16, size * 0.68, size * 0.68)
    painter.drawEllipse(disc)

    # Дорожки
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(255, 255, 255, 34), max(1.0, size * 0.012)))
    for factor in (0.78, 0.63, 0.49):
        side = size * 0.68 * factor
        painter.drawEllipse(
            QRectF(
                size / 2 - side / 2,
                size / 2 - side / 2,
                side,
                side,
            )
        )

    # Пятак и отверстие
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(accent)
    label_side = size * 0.28
    painter.drawEllipse(
        QRectF(
            size / 2 - label_side / 2,
            size / 2 - label_side / 2,
            label_side,
            label_side,
        )
    )
    painter.setBrush(paper)
    hole = max(2.0, size * 0.045)
    painter.drawEllipse(
        QRectF(size / 2 - hole / 2, size / 2 - hole / 2, hole, hole)
    )

    # Киноварная полоса на конверте — примета серии
    painter.setBrush(accent)
    stripe = max(2.0, size * 0.035)
    painter.drawRect(QRectF(size * 0.16, size * 0.83, size * 0.34, stripe))

    painter.end()
    _logo_cache[key] = pixmap
    return pixmap


def app_icon() -> QIcon:
    result = QIcon()
    for size in (16, 24, 32, 48, 64, 128, 256):
        result.addPixmap(logo_pixmap(size, "dark", size * 0.24))
    return result


def clear_cache() -> None:
    _cache.clear()
    _logo_cache.clear()
