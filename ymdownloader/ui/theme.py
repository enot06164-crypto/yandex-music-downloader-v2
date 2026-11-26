"""Дизайн-система «Фонотека»: тёплая бумага, чернила, киноварь.

Визуальный язык — редакционный архив/конверт пластинки: квадратная
геометрия, тонкие линейки, крупные серифные заголовки, моноширинные
подписи и один сильный акцент. Никаких фиолетовых градиентов, стекла
и «мягких» карточек — только бумага, контраст и типографика.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
)
from PySide6.QtWidgets import (
    QApplication,
    QProxyStyle,
    QStyle,
    QStyleOption,
    QWidget,
)

ACCENT_DARK = "#ff6b3d"
ACCENT_LIGHT = "#d9481f"

# Физические цвета бренда не зависят от темы: бумажный конверт,
# чёрная пластинка и киноварный пятак.
BRAND = {
    "paper": "#f2ede3",
    "ink": "#171410",
    "accent": "#d9481f",
}

DARK = {
    "name": "dark",
    "bg": "#13110e",
    "glow": "#1b1814",
    "panel": "#1a1714",
    "panel2": "#231f1a",
    "panel3": "#2d2822",
    "border": "#3a332b",
    "border_soft": "#2a241e",
    "text": "#f2ebdf",
    "muted": "#b9ae9e",
    "faint": "#8b7f70",
    "accent": ACCENT_DARK,
    "accent_deep": "#ff8a62",
    "accent_hover": "#ff835c",
    "accent_text": "#1b0e08",
    "accent_soft": "#3a2118",
    "accent_soft_strong": "#522a1c",
    "mint": "#83c2ad",
    "mint_soft": "#1f2e28",
    "hover": "#26211b",
    "row_alt": "rgba(255, 255, 255, 0.018)",
    "selected": "#3b241a",
    "danger": "#ff8a7a",
    "success": "#86c9a2",
    "warning": "#e8b85c",
    "cover": "#221d18",
    "rail": "#171411",
    "dock": "#100e0c",
    "scroll": "#4a4137",
    "header": "#7d8798",
    "bar": "#0d0b09",
    "bar_text": "#f4ede1",
    "bar_muted": "#a79b8b",
}

LIGHT = {
    "name": "light",
    "bg": "#f2ede3",
    "glow": "#fbf8f1",
    "panel": "#faf6ef",
    "panel2": "#eae3d7",
    "panel3": "#ddd4c5",
    "border": "#d5ccbc",
    "border_soft": "#e4ddd0",
    "text": "#1a1712",
    "muted": "#6d6457",
    "faint": "#9c9080",
    "accent": ACCENT_LIGHT,
    "accent_deep": "#b13916",
    "accent_hover": "#bc3a15",
    "accent_text": "#fff8ef",
    "accent_soft": "#f6d7cb",
    "accent_soft_strong": "#efb9a6",
    "mint": "#2f5d50",
    "mint_soft": "#dde8e1",
    "hover": "#ede7db",
    "row_alt": "rgba(0, 0, 0, 0.018)",
    "selected": "#f3d9cf",
    "danger": "#b3261e",
    "success": "#2f6b4f",
    "warning": "#8a5d00",
    "cover": "#e9e1d4",
    "rail": "#f7f2e9",
    "dock": "#eee7db",
    "scroll": "#c9bfb0",
    "header": "#737d8d",
    "bar": "#171410",
    "bar_text": "#f4ede1",
    "bar_muted": "#a79b8b",
}

SANS_STACK = (
    "Inter",
    "IBM Plex Sans",
    "Noto Sans",
    "Open Sans",
    "Roboto",
    "DejaVu Sans",
    "Liberation Sans",
)
SERIF_STACK = (
    "Playfair Display",
    "Noto Serif Display",
    "Noto Serif",
    "Iowan Old Style",
    "Georgia",
    "DejaVu Serif",
    "Liberation Serif",
)
MONO_STACK = (
    "JetBrains Mono",
    "IBM Plex Mono",
    "Noto Sans Mono",
    "DejaVu Sans Mono",
    "Liberation Mono",
)

_family_cache: dict[str, str] = {}
_font_cache: dict[tuple[int, int, str], QFont] = {}


def _pick_family(stack: tuple[str, ...]) -> str:
    key = stack[0]
    cached = _family_cache.get(key)
    if cached:
        return cached
    available = set(QFontDatabase.families())
    chosen = next((name for name in stack if name in available), stack[-1])
    _family_cache[key] = chosen
    return chosen


def sans_family() -> str:
    return _pick_family(SANS_STACK)


def serif_family() -> str:
    return _pick_family(SERIF_STACK)


def mono_family() -> str:
    return _pick_family(MONO_STACK)


def font(
    size: float = 10.5,
    weight: QFont.Weight = QFont.Weight.Normal,
    *,
    family: str = "sans",
    letter_spacing: float | None = None,
) -> QFont:
    key = (round(size * 10), int(weight.value), family, letter_spacing)
    cached = _font_cache.get(key)
    if cached is not None:
        return QFont(cached)
    chosen = {"sans": sans_family, "serif": serif_family, "mono": mono_family}.get(
        family, sans_family
    )()
    result = QFont(chosen)
    result.setPointSizeF(size)
    result.setWeight(weight)
    if letter_spacing is not None:
        result.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, letter_spacing)
    _font_cache[key] = result
    return QFont(result)


def display_font(size: float = 44, weight: QFont.Weight = QFont.Weight.Bold) -> QFont:
    return font(size, weight, family="serif", letter_spacing=-0.4)


def mono_font(
    size: float = 9,
    weight: QFont.Weight = QFont.Weight.Medium,
    *,
    letter_spacing: float = 0.7,
) -> QFont:
    return font(size, weight, family="mono", letter_spacing=letter_spacing)


def brand_colors() -> dict[str, str]:
    return BRAND


def colors(theme: str | None = None) -> dict[str, str]:
    return LIGHT if (theme or "dark").lower() == "light" else DARK


class AppStyle(QProxyStyle):
    """Fusion + квадратные чекбоксы и радиокнопки в цвете акцента."""

    def __init__(self) -> None:
        super().__init__("Fusion")
        self.palette_colors = DARK

    def set_colors(self, palette_colors: dict[str, str]) -> None:
        self.palette_colors = palette_colors

    def drawPrimitive(
        self,
        element: QStyle.PrimitiveElement,
        option: QStyleOption,
        painter: QPainter,
        widget: QWidget | None = None,
    ) -> None:
        if element in (
            QStyle.PrimitiveElement.PE_IndicatorCheckBox,
            QStyle.PrimitiveElement.PE_IndicatorItemViewItemCheck,
        ):
            self._draw_check(option, painter)
            return
        if element == QStyle.PrimitiveElement.PE_IndicatorRadioButton:
            self._draw_radio(option, painter)
            return
        super().drawPrimitive(element, option, painter, widget)

    def _draw_check(self, option: QStyleOption, painter: QPainter) -> None:
        c = self.palette_colors
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
        checked = bool(option.state & QStyle.StateFlag.State_On) or bool(
            option.state & QStyle.StateFlag.State_NoChange
        )
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        rect = QRectF(option.rect)
        size = min(17.0, max(14.0, min(rect.width(), rect.height()) - 3))
        box = QRectF(
            rect.center().x() - size / 2,
            rect.center().y() - size / 2,
            size,
            size,
        )
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        if checked:
            fill = QColor(c["accent"] if enabled else c["faint"])
            border = fill
        else:
            fill = QColor(c["panel"] if enabled else c["panel2"])
            border = QColor(c["text"] if hovered and enabled else c["faint"])
        painter.setPen(QPen(border, 1))
        painter.setBrush(fill)
        painter.drawRect(box.adjusted(0.5, 0.5, -0.5, -0.5))
        if checked:
            pen = QPen(QColor(c["accent_text"]), max(1.4, size / 9))
            pen.setCapStyle(Qt.PenCapStyle.SquareCap)
            pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
            painter.setPen(pen)
            path = QPainterPath()
            path.moveTo(box.left() + size * 0.24, box.top() + size * 0.52)
            path.lineTo(box.left() + size * 0.43, box.top() + size * 0.71)
            path.lineTo(box.left() + size * 0.79, box.top() + size * 0.30)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)
        painter.restore()

    def _draw_radio(self, option: QStyleOption, painter: QPainter) -> None:
        c = self.palette_colors
        enabled = bool(option.state & QStyle.StateFlag.State_Enabled)
        checked = bool(option.state & QStyle.StateFlag.State_On)
        rect = QRectF(option.rect)
        size = min(18.0, max(16.0, min(rect.width(), rect.height()) - 2))
        box = QRectF(rect.center().x() - size / 2, rect.center().y() - size / 2, size, size)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(c["accent"] if checked else c["border"]), 1.3))
        painter.setBrush(QColor(c["panel"]))
        painter.drawEllipse(box.adjusted(0.6, 0.6, -0.6, -0.6))
        if checked:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(c["accent"] if enabled else c["faint"]))
            painter.drawEllipse(box.adjusted(size * 0.3, size * 0.3, -size * 0.3, -size * 0.3))
        painter.restore()


def _make_palette(c: dict[str, str]) -> QPalette:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(c["bg"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(c["text"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(c["panel"]))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(c["panel"]))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(c["text"]))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(c["bg"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(c["text"]))
    palette.setColor(QPalette.ColorRole.Button, QColor(c["panel2"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(c["text"]))
    palette.setColor(QPalette.ColorRole.BrightText, QColor(c["danger"]))
    palette.setColor(QPalette.ColorRole.Link, QColor(c["accent_deep"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(c["accent"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(c["accent_text"]))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(c["faint"]))
    disabled = QColor(c["faint"])
    for role in (
        QPalette.ColorRole.Text,
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.ButtonText,
    ):
        palette.setColor(QPalette.ColorGroup.Disabled, role, disabled)
    return palette


def build_qss(c: dict[str, str]) -> str:
    sans = sans_family()
    serif = serif_family()
    mono = mono_family()
    return f"""
* {{
    outline: none;
}}
QWidget {{
    color: {c['text']};
    font-family: "{sans}";
    font-size: 13px;
}}
QMainWindow, QDialog {{
    background: {c['bg']};
}}
QWidget#CentralArea, QWidget#PageStack {{
    background: {c['bg']};
}}
QStackedWidget {{
    background: transparent;
}}
QLabel {{
    background: transparent;
}}
QLabel#Muted {{
    color: {c['muted']};
}}
QLabel#Faint {{
    color: {c['faint']};
    font-family: "{mono}";
    font-size: 10px;
    letter-spacing: 0.5px;
}}
QFrame#HLine {{
    background: {c['border']};
    border: none;
    max-height: 1px;
}}
QScrollArea {{
    background: transparent;
    border: none;
}}
QScrollArea > QWidget > QWidget {{
    background: transparent;
}}
QAbstractScrollArea::corner {{
    background: transparent;
}}

/* ── Sidebar ───────────────────────────────────────────────────────── */
QFrame#Sidebar {{
    background: {c['rail']};
    border: none;
    border-right: 1px solid {c['border']};
}}
QLabel#SidebarBrand {{
    color: {c['text']};
    font-size: 17px;
    font-weight: 900;
    letter-spacing: 1px;
}}
QLabel#SidebarTagline {{
    color: {c['faint']};
    font-family: "{mono}";
    font-size: 8px;
    letter-spacing: 1.5px;
}}
QLabel#SidebarSection {{
    color: {c['faint']};
    font-family: "{mono}";
    font-size: 8px;
    font-weight: 600;
    letter-spacing: 2px;
    padding: 0 10px;
}}
QToolButton#NavButton {{
    background: transparent;
    color: {c['muted']};
    border: none;
    border-left: 2px solid transparent;
    padding: 8px 10px;
    text-align: left;
    font-family: "{mono}";
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 0.5px;
}}
QToolButton#NavButton:hover {{
    background: {c['hover']};
    color: {c['text']};
}}
QToolButton#NavButton:checked {{
    background: {c['text']};
    color: {c['bg']};
    border-left: 2px solid {c['accent']};
}}
QToolButton#NavButton:disabled {{
    color: {c['faint']};
}}
QToolButton#NavButton:focus:!checked {{
    border: none;
    border-bottom: 2px solid {c['accent_deep']};
}}
QLabel#SidebarCard {{
    color: {c['muted']};
    background: transparent;
    border: 1px solid {c['border']};
    padding: 10px;
    font-family: "{mono}";
    font-size: 9px;
    letter-spacing: 0.4px;
}}

/* ── Top bar ───────────────────────────────────────────────────────── */
QWidget#TopBar {{
    background: {c['bg']};
    border-bottom: 1px solid {c['border']};
}}
QLabel#CrumbSection {{
    color: {c['faint']};
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 600;
    letter-spacing: 2px;
}}
QLabel#CrumbCurrent {{
    color: {c['text']};
    font-family: "{mono}";
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1px;
}}
QToolButton#CrumbButton {{
    background: transparent;
    border: none;
    color: {c['faint']};
    font-family: "{mono}";
    font-size: 10px;
    letter-spacing: 0.8px;
    padding: 4px 2px;
}}
QToolButton#CrumbButton:hover {{
    color: {c['accent_deep']};
}}
QToolButton#CrumbButton:disabled {{
    color: {c['faint']};
}}
QToolButton#AccountButton {{
    background: transparent;
    border: 1px solid {c['border']};
    color: {c['text']};
    padding: 5px 10px;
    font-family: "{mono}";
    font-size: 10px;
    font-weight: 600;
    letter-spacing: 0.4px;
}}
QToolButton#AccountButton:hover {{
    border-color: {c['text']};
}}
QToolButton#IconButton, QPushButton#IconButton {{
    background: transparent;
    border: 1px solid transparent;
    padding: 0;
}}
QToolButton#IconButton:hover, QPushButton#IconButton:hover {{
    background: {c['hover']};
    border-color: {c['border']};
}}
QToolButton#IconButton:pressed, QPushButton#IconButton:pressed {{
    background: {c['selected']};
}}

/* ── Page furniture ────────────────────────────────────────────────── */
QFrame#PageHeader {{
    background: transparent;
    border: none;
    border-bottom: 1px solid {c['border']};
}}
QLabel#HeroTitle {{
    color: {c['text']};
    font-family: "{serif}";
    font-size: 34px;
    font-weight: 700;
    letter-spacing: -0.3px;
}}
QLabel#HeroSubtitle {{
    color: {c['muted']};
    font-family: "{mono}";
    font-size: 10px;
    letter-spacing: 0.6px;
}}
QLabel#PageTitle {{
    color: {c['text']};
    font-family: "{serif}";
    font-size: 32px;
    font-weight: 700;
    letter-spacing: -0.3px;
}}
QLabel#PageSubtitle {{
    color: {c['muted']};
    font-family: "{mono}";
    font-size: 10px;
    letter-spacing: 0.7px;
}}
QLabel#SectionTitle {{
    color: {c['text']};
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 1.8px;
}}
QLabel#SectionIndex {{
    color: {c['accent_deep']};
    font-family: "{mono}";
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1px;
}}
QLabel#ToolbarSummary {{
    color: {c['faint']};
    font-family: "{mono}";
    font-size: 9px;
    letter-spacing: 0.8px;
}}
QLabel#FieldLabel {{
    color: {c['muted']};
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 600;
    letter-spacing: 0.8px;
}}
QLabel#HeroCover, QLabel#InfoCover {{
    background: {c['cover']};
    border: 1px solid {c['border']};
}}
QLineEdit#SearchField {{
    background: transparent;
    border: none;
    border-bottom: 2px solid {c['text']};
    border-radius: 0;
    padding: 8px 4px;
    font-size: 15px;
}}
QLineEdit#SearchField:focus {{
    border-bottom-color: {c['accent']};
}}
QFrame#StatBlock {{
    background: transparent;
    border: none;
    border-right: 1px solid {c['border']};
}}
QFrame#StatBlock QLabel {{
    background: transparent;
}}
QLabel#DeviceCode {{
    color: {c['accent_deep']};
    font-family: "{mono}";
    font-size: 26px;
    font-weight: 700;
    letter-spacing: 6px;
}}
QFrame#WelcomeFeature {{
    background: transparent;
    border: none;
    border-top: 1px solid {c['border_soft']};
}}
QLabel#StatusIndex, QLabel#FeatureIndex {{
    color: {c['accent_deep']};
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 1px;
}}
QLabel#StatusTitle {{
    color: {c['text']};
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 1px;
}}
QLabel#FeatureTitle {{
    color: {c['text']};
    font-size: 13px;
    font-weight: 700;
}}
QFrame#Card {{
    background: {c['panel']};
    border: 1px solid {c['border']};
    border-radius: 0;
}}
QFrame#SettingsSection {{
    background: transparent;
    border: none;
    border-top: 1px solid {c['border']};
}}
QWidget#SettingsFooter {{
    background: {c['bg']};
    border-top: 1px solid {c['border']};
}}
QLabel#Badge, QLabel#CountBadge {{
    color: {c['muted']};
    border: 1px solid {c['border']};
    padding: 2px 7px;
    font-family: "{mono}";
    font-size: 9px;
    letter-spacing: 0.6px;
}}
QLabel#PlusBadge {{
    color: {c['success']};
    border: 1px solid {c['success']};
    padding: 2px 7px;
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 1px;
}}
QLabel#WarnBadge {{
    color: {c['warning']};
    border: 1px solid {c['warning']};
    padding: 2px 7px;
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 0.6px;
}}
QLabel#QueueBadge {{
    background: {c['accent']};
    color: {c['accent_text']};
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 800;
    border: none;
}}
QLabel#QueuePill {{
    background: {c['accent']};
    color: {c['accent_text']};
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 800;
}}

/* ── Buttons ───────────────────────────────────────────────────────── */
QPushButton {{
    background: {c['panel2']};
    color: {c['text']};
    border: 1px solid {c['border']};
    border-radius: 0;
    padding: 7px 14px;
    font-size: 12px;
    font-weight: 600;
}}
QPushButton:hover {{
    background: {c['hover']};
    border-color: {c['text']};
}}
QPushButton:pressed {{
    background: {c['selected']};
}}
QPushButton:focus {{
    border: 2px solid {c['accent']};
}}
QPushButton:disabled {{
    background: {c['panel']};
    color: {c['faint']};
    border-color: {c['border_soft']};
}}
QPushButton[accent="true"] {{
    background: {c['accent']};
    color: {c['accent_text']};
    border-color: {c['accent']};
    font-weight: 700;
}}
QPushButton[accent="true"]:hover {{
    background: {c['accent_hover']};
    border-color: {c['accent_hover']};
}}
QPushButton[accent="true"]:pressed {{
    background: {c['accent_deep']};
    border-color: {c['accent_deep']};
}}
QPushButton[accent="true"]:disabled {{
    background: {c['panel2']};
    color: {c['faint']};
    border-color: {c['border']};
}}
QPushButton[flat="true"] {{
    background: transparent;
    border-color: transparent;
    color: {c['muted']};
    padding: 6px 9px;
}}
QPushButton[flat="true"]:hover {{
    background: transparent;
    border-color: {c['border']};
    color: {c['text']};
}}
QPushButton[danger="true"] {{
    background: transparent;
    border-color: transparent;
    color: {c['danger']};
}}
QPushButton[danger="true"]:hover {{
    background: transparent;
    border-color: {c['danger']};
    color: {c['danger']};
}}
QPushButton[similar="true"] {{
    background: transparent;
    border: none;
    border-bottom: 1px solid {c['border_soft']};
    color: {c['muted']};
    text-align: left;
    padding: 6px 2px;
    font-size: 11px;
    font-weight: 500;
}}
QPushButton[similar="true"]:hover {{
    background: transparent;
    border-bottom-color: {c['accent']};
    color: {c['text']};
}}

/* ── Inputs ────────────────────────────────────────────────────────── */
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {c['panel']};
    color: {c['text']};
    border: 1px solid {c['border']};
    border-radius: 0;
    padding: 7px 9px;
    selection-background-color: {c['accent']};
    selection-color: {c['accent_text']};
}}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {c['accent']};
    background: {c['panel']};
}}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{
    color: {c['faint']};
    background: {c['panel']};
    border-color: {c['border_soft']};
}}
QComboBox::drop-down {{
    border: none;
    width: 24px;
}}
QComboBox QAbstractItemView {{
    background: {c['panel']};
    color: {c['text']};
    border: 1px solid {c['border']};
    selection-background-color: {c['accent_soft']};
    selection-color: {c['text']};
    outline: none;
}}
QComboBox QAbstractItemView::item {{
    padding: 6px 8px;
    min-height: 22px;
}}
QSpinBox::up-button, QSpinBox::down-button {{
    width: 18px;
    border-left: 1px solid {c['border']};
    background: {c['panel2']};
}}
QCheckBox {{
    spacing: 8px;
    color: {c['text']};
}}
QPlainTextEdit, QTextEdit {{
    background: {c['panel']};
    color: {c['text']};
    border: 1px solid {c['border']};
    border-radius: 0;
    padding: 8px;
    selection-background-color: {c['accent']};
    selection-color: {c['accent_text']};
}}

/* ── Tabs ──────────────────────────────────────────────────────────── */
QTabWidget::pane {{
    border: none;
    border-top: 1px solid {c['border']};
    background: transparent;
}}
QTabWidget::tab-bar {{
    left: 0;
}}
QTabBar {{
    background: transparent;
}}
QTabBar::tab {{
    background: transparent;
    color: {c['faint']};
    border: none;
    border-bottom: 2px solid transparent;
    padding: 10px 16px;
    margin-right: 8px;
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 1.4px;
}}
QTabBar::tab:selected {{
    color: {c['text']};
    border-bottom-color: {c['accent']};
}}
QTabBar::tab:hover:!selected {{
    color: {c['muted']};
}}

/* ── Tables ────────────────────────────────────────────────────────── */
QTableView {{
    background: transparent;
    alternate-background-color: transparent;
    border: none;
    gridline-color: {c['border_soft']};
    selection-background-color: {c['selected']};
    selection-color: {c['text']};
}}
QTableView::item {{
    border-bottom: 1px solid {c['border_soft']};
    padding: 0 8px;
}}
QTableView::item:hover {{
    background: {c['hover']};
}}
QTableView::item:selected {{
    background: {c['selected']};
    color: {c['text']};
}}
QHeaderView {{
    background: transparent;
    border: none;
}}
QHeaderView::section {{
    background: transparent;
    color: {c.get('header', c['faint'])};
    border: none;
    border-bottom: 1px solid {c['border']};
    padding: 6px 8px;
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 1.4px;
}}
QTableCornerButton::section {{
    background: transparent;
    border: none;
}}
QListWidget {{
    background: transparent;
    border: none;
    outline: none;
}}

/* ── Scrollbars ────────────────────────────────────────────────────── */
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 0;
}}
QScrollBar::handle:vertical {{
    background: {c['scroll']};
    min-height: 32px;
    border-radius: 0;
}}
QScrollBar::handle:vertical:hover {{
    background: {c['muted']};
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 0;
}}
QScrollBar::handle:horizontal {{
    background: {c['scroll']};
    min-width: 32px;
    border-radius: 0;
}}
QScrollBar::handle:horizontal:hover {{
    background: {c['muted']};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{
    width: 0;
    height: 0;
    background: transparent;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
}}

/* ── Progress ──────────────────────────────────────────────────────── */
QProgressBar {{
    background: {c['panel2']};
    border: 1px solid {c['border']};
    border-radius: 0;
    text-align: center;
    color: {c['text']};
}}
QProgressBar::chunk {{
    background: {c['accent']};
    border-radius: 0;
}}

/* ── Menus / tooltips ──────────────────────────────────────────────── */
QMenu {{
    background: {c['panel']};
    color: {c['text']};
    border: 1px solid {c['border']};
    padding: 4px;
}}
QMenu::item {{
    padding: 7px 22px 7px 12px;
    color: {c['text']};
}}
QMenu::item:selected {{
    background: {c['accent_soft']};
    color: {c['text']};
}}
QMenu::item:disabled {{
    color: {c['faint']};
}}
QMenu::separator {{
    height: 1px;
    background: {c['border']};
    margin: 4px 6px;
}}
QMenu::icon {{
    padding-left: 4px;
}}
QToolTip {{
    background: {c['text']};
    color: {c['bg']};
    border: none;
    padding: 5px 7px;
    font-family: "{mono}";
    font-size: 10px;
}}
QMessageBox {{
    background: {c['panel']};
}}
QStatusBar {{
    background: {c['bg']};
    border-top: 1px solid {c['border']};
}}
QStatusBar::item {{
    border: none;
}}
QSlider::groove:horizontal {{
    height: 4px;
    background: {c['panel3']};
    border-radius: 0;
}}
QSlider::handle:horizontal {{
    width: 14px;
    margin: -5px 0;
    border-radius: 0;
    background: {c['accent']};
}}
QSlider::sub-page:horizontal {{
    background: {c['accent']};
    border-radius: 0;
}}

/* ── Bottom transport ──────────────────────────────────────────────── */
QWidget#DockArea {{
    background: {c['bg']};
    border-top: 1px solid {c['border']};
}}
QWidget#BottomBar {{
    background: {c['bar']};
    border: none;
    border-radius: 0;
}}
QWidget#BottomBar QLabel {{
    background: transparent;
    color: {c['bar_text']};
}}
QWidget#BottomBar QLabel#QueuePill {{
    background: {c['accent']};
    color: {c['accent_text']};
    border: none;
}}
QWidget#BottomBar QLabel#Muted {{
    color: {c['bar_muted']};
}}
QWidget#BottomBar QLabel#Faint {{
    color: {c['bar_muted']};
    font-family: "{mono}";
    font-size: 9px;
}}
QWidget#BottomBar QLabel#QueueSummary {{
    color: {c['bar_text']};
    font-family: "{mono}";
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.6px;
}}
QWidget#BottomBar QLabel#QueueError {{
    color: {c['danger']};
    font-family: "{mono}";
    font-size: 9px;
    letter-spacing: 0.6px;
}}
QWidget#BottomBar QPushButton {{
    background: transparent;
    border: 1px solid transparent;
    color: {c['bar_text']};
}}
QWidget#BottomBar QPushButton:hover {{
    background: #2a241d;
    border-color: {c['border']};
}}
QWidget#BottomBar QPushButton[flat="true"] {{
    color: {c['bar_text']};
    border-color: transparent;
}}
QWidget#BottomBar QPushButton[flat="true"]:hover {{
    border-color: {c['bar_muted']};
    color: {c['bar_text']};
}}
QWidget#BottomBar QProgressBar {{
    background: #3a332b;
    border: none;
}}
QWidget#BottomBar QProgressBar::chunk {{
    background: {c['accent']};
}}

/* ── Info panel ────────────────────────────────────────────────────── */
QFrame#InfoPanel {{
    background: {c['panel']};
    border: none;
    border-left: 1px solid {c['border']};
}}
QLabel#InfoTitle {{
    color: {c['text']};
    font-family: "{serif}";
    font-size: 23px;
    font-weight: 700;
    letter-spacing: -0.2px;
}}
QLabel#InfoKicker {{
    color: {c['faint']};
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 600;
    letter-spacing: 1.6px;
}}
QLabel#InfoSectionTitle {{
    color: {c['text']};
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 1.6px;
}}
QFrame#InfoRule {{
    background: {c['border']};
    border: none;
    max-height: 1px;
}}

/* ── Welcome / empty states ────────────────────────────────────────── */
QLabel#WelcomeEyebrow {{
    color: {c['accent_deep']};
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 2px;
}}
QLabel#WelcomeDisplay {{
    color: {c['text']};
    font-family: "{serif}";
    font-size: 44px;
    font-weight: 700;
    letter-spacing: -0.5px;
}}
QLabel#WelcomeLead {{
    color: {c['muted']};
    font-size: 14px;
    line-height: 1.5;
}}
QLabel#WelcomeFootnote {{
    color: {c['faint']};
    font-family: "{mono}";
    font-size: 9px;
    letter-spacing: 0.3px;
}}
QFrame#WelcomeStatus {{
    background: {c['panel']};
    border: 1px solid {c['border']};
    border-left: 3px solid {c['accent']};
    border-radius: 0;
}}
QFrame#WelcomeChip {{
    background: transparent;
    border: 1px solid {c['border']};
    border-radius: 0;
}}
QFrame#EmptyIcon {{
    background: {c['panel']};
    border: 1px solid {c['border']};
    border-radius: 0;
}}
QLabel#ShowcaseBadge {{
    color: {c['accent_deep']};
    font-family: "{mono}";
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 2px;
}}
QLabel#ShowcaseTitle {{
    color: {c['text']};
    font-family: "{serif}";
    font-size: 26px;
    font-weight: 700;
    letter-spacing: -0.2px;
}}
QLabel#ShowcaseText {{
    color: {c['muted']};
    font-size: 12px;
}}
QLabel#StatChip {{
    color: {c['muted']};
    border: 1px solid {c['border']};
    padding: 3px 7px;
    font-family: "{mono}";
    font-size: 9px;
    letter-spacing: 0.6px;
}}
QLabel#StatValue {{
    color: {c['text']};
    font-family: "{serif}";
    font-size: 26px;
    font-weight: 700;
}}
QLabel#StatLabel {{
    color: {c['faint']};
    font-family: "{mono}";
    font-size: 8px;
    font-weight: 600;
    letter-spacing: 1.4px;
}}
QFrame#Toast {{
    background: {c['text']};
    border: none;
    border-left: 3px solid {c['accent']};
    border-radius: 0;
}}
QFrame#Toast QLabel {{
    color: {c['bg']};
    background: transparent;
}}
QFrame#Toast[level="success"] {{ border-left-color: {c['success']}; }}
QFrame#Toast[level="warning"] {{ border-left-color: {c['warning']}; }}
QFrame#Toast[level="error"] {{ border-left-color: {c['danger']}; }}
"""


_style: AppStyle | None = None
_theme_listeners: list[Callable[[], None]] = []


def subscribe_theme(listener: Callable[[], None]) -> Callable[[], None]:
    """Регистрирует обработчик смены темы. Возвращает функцию отписки."""
    _theme_listeners.append(listener)

    def unsubscribe() -> None:
        try:
            _theme_listeners.remove(listener)
        except ValueError:
            pass

    return unsubscribe


def current_colors() -> dict[str, str]:
    app = QApplication.instance()
    if app is not None:
        value = app.property("ym_colors")
        if isinstance(value, dict):
            return value
    return DARK


def apply_theme(app: QApplication, theme: str = "dark") -> dict[str, str]:
    global _style
    c = colors(theme)
    app.setProperty("ym_theme", c["name"])
    app.setProperty("ym_colors", c)
    if _style is None:
        _style = AppStyle()
        app.setStyle(_style)
    _style.set_colors(c)
    _style.polish(app)
    app.setPalette(_make_palette(c))

    base = font(10.5)
    base.setHintingPreference(QFont.HintingPreference.PreferFullHinting)
    base.setStyleStrategy(
        QFont.StyleStrategy.PreferAntialias | QFont.StyleStrategy.NoSubpixelAntialias
    )
    app.setFont(base)

    app.setStyleSheet(build_qss(c))
    for widget in app.allWidgets():
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()
    for listener in list(_theme_listeners):
        try:
            listener()
        except Exception:
            pass
    return c
