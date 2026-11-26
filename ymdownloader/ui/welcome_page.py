"""Стартовая страница: вход в личный архив и обложка «пластинки»."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .widgets import make_button


class ArchiveSleeve(QWidget):
    """Нарисованный конверт пластинки — главный визуальный якорь стартовой."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setMinimumSize(300, 300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = min(self.width(), self.height())
        if side <= 0:
            return
        x = (self.width() - side) / 2
        y = (self.height() - side) / 2
        rect = QRectF(x, y, side, side)

        brand = theme.brand_colors()
        paper = QColor(brand["paper"])
        ink = QColor(brand["ink"])
        accent = QColor(brand["accent"])
        soft = QColor(23, 20, 16, 92)

        painter.fillRect(rect, paper)
        border = max(1.0, side * 0.006)
        painter.setPen(QPen(ink, border))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(rect.adjusted(border / 2, border / 2, -border / 2, -border / 2))

        # Киноварная полоса на корешке
        painter.fillRect(
            QRectF(rect.left(), rect.top(), side * 0.045, side),
            accent,
        )

        mono = QFont(theme.mono_family())
        mono.setPixelSize(max(6, int(side * 0.024)))
        mono.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.1)
        painter.setFont(mono)
        painter.setPen(ink)
        painter.drawText(
            QRectF(rect.left() + side * 0.09, rect.top() + side * 0.055, side * 0.5, side * 0.05),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "YM / ЛИЧНЫЙ АРХИВ",
        )
        painter.setPen(soft)
        painter.drawText(
            QRectF(rect.right() - side * 0.25, rect.top() + side * 0.055, side * 0.16, side * 0.05),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            "YM–001",
        )

        # Пластинка
        disc_side = side * 0.58
        disc = QRectF(
            rect.center().x() - disc_side / 2,
            rect.top() + side * 0.17,
            disc_side,
            disc_side,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawEllipse(disc)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(242, 237, 227, 38), max(1.0, side * 0.002)))
        for factor in (0.84, 0.72, 0.60, 0.49):
            groove = disc_side * factor
            painter.drawEllipse(
                QRectF(
                    disc.center().x() - groove / 2,
                    disc.center().y() - groove / 2,
                    groove,
                    groove,
                )
            )
        label_side = disc_side * 0.28
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(
            QRectF(
                disc.center().x() - label_side / 2,
                disc.center().y() - label_side / 2,
                label_side,
                label_side,
            )
        )
        painter.setBrush(paper)
        hole = max(2.0, side * 0.012)
        painter.drawEllipse(
            QRectF(disc.center().x() - hole / 2, disc.center().y() - hole / 2, hole, hole)
        )

        # Выходные данные
        title_font = QFont(theme.serif_family())
        title_font.setPixelSize(max(12, int(side * 0.05)))
        title_font.setWeight(QFont.Weight.Bold)
        painter.setFont(title_font)
        painter.setPen(ink)
        painter.drawText(
            QRectF(rect.left() + side * 0.09, rect.bottom() - side * 0.19, side * 0.75, side * 0.08),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "Музыка остаётся.",
        )
        painter.setFont(mono)
        painter.setPen(soft)
        painter.drawText(
            QRectF(rect.left() + side * 0.09, rect.bottom() - side * 0.10, side * 0.7, side * 0.04),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "SIDE A · 33⅓ RPM · STEREO",
        )

        # Штрихкод
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        bar_x = rect.right() - side * 0.14
        bar_y = rect.bottom() - side * 0.105
        for index, width_factor in enumerate(
            (0.004, 0.007, 0.004, 0.007, 0.004, 0.004, 0.007, 0.004,
             0.004, 0.007, 0.004, 0.007, 0.004, 0.004)
        ):
            painter.drawRect(
                QRectF(bar_x + index * side * 0.007, bar_y, side * width_factor, side * 0.045)
            )

        painter.end()


class WelcomePage(QWidget):
    loginRequested = Signal()
    settingsRequested = Signal()
    queueRequested = Signal()

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setObjectName("WelcomePage")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll)

        body = QWidget(scroll)
        scroll.setWidget(body)
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(48, 34, 48, 30)
        body_layout.setSpacing(0)
        body_layout.addStretch(1)

        content = QWidget(body)
        content.setMaximumWidth(1180)
        content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        body_layout.addWidget(content, 100)
        body_layout.addStretch(1)

        row = QHBoxLayout(content)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(48)
        row.addWidget(self._build_left(content), 58)
        row.addWidget(self._build_sleeve_column(content), 42)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.login_button.setFocus(Qt.FocusReason.OtherFocusReason)

    # ------------------------------------------------------------------ left
    def _build_left(self, parent: QWidget) -> QWidget:
        left = QWidget(parent)
        left.setMaximumWidth(660)
        layout = QVBoxLayout(left)
        layout.setContentsMargins(0, 8, 0, 4)
        layout.setSpacing(12)

        eyebrow = QLabel("YM DOWNLOADER  /  ЛИЧНЫЙ АРХИВ", left)
        eyebrow.setObjectName("WelcomeEyebrow")
        layout.addWidget(eyebrow)

        title = QLabel(left)
        title.setObjectName("WelcomeDisplay")
        title.setTextFormat(Qt.TextFormat.RichText)
        title.setText(
            "Музыка,<br>"
            f'<span style="color:{theme.current_colors()["accent"]};">которая остаётся.</span>'
        )
        title.setFont(theme.display_font(44))
        title.setWordWrap(True)
        title.setMaximumWidth(620)
        layout.addWidget(title)

        lead = QLabel(
            "Треки, альбомы, подкасты и аудиокниги из Яндекс.Музыки — "
            "в FLAC или MP3, с тегами, обложками и текстами. Файлы лежат "
            "у вас, а не в чужом облаке.",
            left,
        )
        lead.setObjectName("WelcomeLead")
        lead.setWordWrap(True)
        lead.setMaximumWidth(560)
        layout.addWidget(lead)

        self.status_card = QFrame(left)
        self.status_card.setObjectName("WelcomeStatus")
        status_layout = QHBoxLayout(self.status_card)
        status_layout.setContentsMargins(14, 11, 14, 11)
        status_layout.setSpacing(14)
        status_index = QLabel("01", self.status_card)
        status_index.setObjectName("StatusIndex")
        status_index.setAlignment(Qt.AlignmentFlag.AlignTop)
        status_layout.addWidget(status_index)
        status_text = QVBoxLayout()
        status_text.setSpacing(2)
        status_title = QLabel("ВХОД НЕ ВЫПОЛНЕН", self.status_card)
        status_title.setObjectName("StatusTitle")
        status_text.addWidget(status_title)
        status_hint = QLabel(
            "Настройки, очередь и история доступны без входа. "
            "Пароль вводится только на сайте Яндекса.",
            self.status_card,
        )
        status_hint.setObjectName("Muted")
        status_hint.setWordWrap(True)
        status_text.addWidget(status_hint)
        status_layout.addLayout(status_text, 1)
        layout.addWidget(self.status_card)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        self.login_button = make_button(
            "Войти в Яндекс.Музыку", "user", accent=True, parent=left
        )
        self.login_button.setMinimumHeight(42)
        self.login_button.setMinimumWidth(220)
        self.login_button.setAccessibleName("Войти в Яндекс.Музыку")
        self.login_button.clicked.connect(self.loginRequested)
        buttons.addWidget(self.login_button)
        self.settings_button = make_button("Настройки", "settings", flat=True, parent=left)
        self.settings_button.clicked.connect(self.settingsRequested)
        buttons.addWidget(self.settings_button)
        self.queue_button = make_button("Очередь", "queue", flat=True, parent=left)
        self.queue_button.clicked.connect(self.queueRequested)
        buttons.addWidget(self.queue_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        layout.addSpacing(8)
        features = (
            ("01", "FLAC и MP3", "Lossless для Плюса, 320 и 192 кбит/с — без лишних движений."),
            ("02", "Теги и обложки", "Исполнитель, альбом, номер, ISRC и cover.jpg рядом с файлом."),
            ("03", "Докачка", "Обрыв связи не обнуляет загрузку: очередь продолжит с места остановки."),
        )
        for index, heading, description in features:
            row = QFrame(left)
            row.setObjectName("WelcomeFeature")
            row_layout = QHBoxLayout(row)
            row_layout.setContentsMargins(0, 9, 0, 9)
            row_layout.setSpacing(14)
            number = QLabel(index, row)
            number.setObjectName("FeatureIndex")
            number.setAlignment(Qt.AlignmentFlag.AlignTop)
            row_layout.addWidget(number)
            text_box = QVBoxLayout()
            text_box.setSpacing(2)
            heading_label = QLabel(heading, row)
            heading_label.setObjectName("FeatureTitle")
            text_box.addWidget(heading_label)
            description_label = QLabel(description, row)
            description_label.setObjectName("Muted")
            description_label.setWordWrap(True)
            text_box.addWidget(description_label)
            row_layout.addLayout(text_box, 1)
            layout.addWidget(row)

        layout.addStretch(1)
        self.login_button.setFocus()
        return left

    # ------------------------------------------------------------------ right
    def _build_sleeve_column(self, parent: QWidget) -> QWidget:
        column = QWidget(parent)
        column.setMinimumWidth(300)
        column.setMaximumWidth(520)
        layout = QVBoxLayout(column)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addStretch(1)
        self.sleeve = ArchiveSleeve(column)
        layout.addWidget(self.sleeve, 1)
        caption = QHBoxLayout()
        caption.setContentsMargins(2, 0, 2, 0)
        left = QLabel("ОБЛОЖКА · YM–001", column)
        left.setObjectName("Faint")
        caption.addWidget(left)
        caption.addStretch(1)
        right = QLabel("33⅓ · STEREO", column)
        right.setObjectName("Faint")
        caption.addWidget(right)
        layout.addLayout(caption)
        layout.addStretch(1)
        return column
