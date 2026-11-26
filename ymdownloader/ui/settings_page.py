"""Страница настроек: папка, шаблон, качество, теги, тема, кэш, аккаунт."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..config import QUALITY_LABELS, QUALITY_VALUES
from ..errors import UserError
from ..logging_setup import set_level
from ..models import TrackData, format_size, tracks_word
from ..naming import render_path, validate_template
from . import theme
from .widgets import hline, make_button, open_path

log = logging.getLogger(__name__)

_PREVIEW_TRACK = TrackData(
    id="12345678",
    title="Название трека",
    artists="Исполнитель",
    album="Альбом",
    album_artist="Исполнитель",
    num=3,
    disc=1,
    year=2024,
    genre="Pop",
)


class SettingsPage(QWidget):
    saved = Signal()
    themeChanged = Signal(str)
    loginRequested = Signal()
    loggedOut = Signal()
    cacheCleared = Signal()

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._account_task: asyncio.Task | None = None
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(120)
        self._preview_timer.timeout.connect(self._update_preview)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header = QWidget(self)
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(40, 26, 40, 16)
        header_layout.setSpacing(4)
        eyebrow = QLabel("09  /  НАСТРОЙКИ", header)
        eyebrow.setObjectName("WelcomeEyebrow")
        header_layout.addWidget(eyebrow)
        title = QLabel("Настройки архива", header)
        title.setObjectName("PageTitle")
        header_layout.addWidget(title)
        subtitle = QLabel("Изменения применяются сразу после сохранения.", header)
        subtitle.setObjectName("PageSubtitle")
        header_layout.addWidget(subtitle)
        outer.addWidget(header)
        outer.addWidget(hline(self))

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll, 1)
        content = QWidget(scroll)
        scroll.setWidget(content)
        outer_content = QHBoxLayout(content)
        outer_content.setContentsMargins(0, 0, 0, 0)
        outer_content.addStretch(1)
        column = QWidget(content)
        column.setMaximumWidth(1040)
        column.setMinimumWidth(680)
        self.content_layout = QVBoxLayout(column)
        self.content_layout.setContentsMargins(40, 4, 40, 28)
        self.content_layout.setSpacing(0)
        outer_content.addWidget(column, 100)
        outer_content.addStretch(1)

        self._section_number = 0
        self._build_download_card()
        self._build_tags_card()
        self._build_interface_card()
        self._build_cache_card()
        self._build_account_card()
        self.content_layout.addStretch(1)

        footer = QWidget(self)
        footer.setObjectName("SettingsFooter")
        footer.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        footer_layout = QHBoxLayout(footer)
        footer_layout.setContentsMargins(40, 12, 40, 14)
        footer_layout.setSpacing(8)
        self.footer_status = QLabel("", footer)
        self.footer_status.setObjectName("Faint")
        footer_layout.addWidget(self.footer_status)
        footer_layout.addStretch(1)
        reset = make_button("Сбросить", "refresh", flat=True, parent=footer)
        reset.clicked.connect(self._reset)
        footer_layout.addWidget(reset)
        self.save_button = make_button("Сохранить", "check", accent=True, parent=footer)
        self.save_button.setAccessibleName("Сохранить настройки")
        self.save_button.clicked.connect(self._save)
        footer_layout.addWidget(self.save_button)
        outer.addWidget(footer)

        self._load_values()
        self._update_account()
        self._update_cache_stats()

    # ------------------------------------------------------------------ cards
    def _card(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        self._section_number += 1
        card = QFrame(self)
        card.setObjectName("SettingsSection")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 20, 0, 22)
        layout.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(12)
        index = QLabel(f"{self._section_number:02d}", card)
        index.setObjectName("SectionIndex")
        head.addWidget(index, 0, Qt.AlignmentFlag.AlignTop)
        label = QLabel(title.upper(), card)
        label.setObjectName("SectionTitle")
        head.addWidget(label)
        head.addStretch(1)
        layout.addLayout(head)
        self.content_layout.addWidget(card)
        return card, layout

    @staticmethod
    def _label(text: str, parent: QWidget | None = None) -> QLabel:
        label = QLabel(text.upper(), parent)
        label.setObjectName("FieldLabel")
        label.setMinimumWidth(196)
        label.setWordWrap(True)
        return label

    @staticmethod
    def _helper(text: str, parent: QWidget) -> QLabel:
        label = QLabel(text, parent)
        label.setObjectName("Faint")
        label.setWordWrap(True)
        # QLabel считает высоту переноса по своей минимальной ширине; без этого
        # QFormLayout выделяет подсказкам лишние строки и форма выглядит рыхлой.
        label.setMinimumWidth(470)
        return label

    def _form(self, card: QFrame) -> QFormLayout:
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(20)
        form.setVerticalSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setFormAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        return form

    def _build_download_card(self) -> None:
        card, layout = self._card("Загрузки")
        form = self._form(card)
        layout.addLayout(form)

        folder_widget = QWidget(card)
        folder_row = QHBoxLayout(folder_widget)
        folder_row.setContentsMargins(0, 0, 0, 0)
        folder_row.setSpacing(6)
        self.folder_edit = QLineEdit(folder_widget)
        self.folder_edit.setPlaceholderText("Папка для скачанной музыки")
        folder_row.addWidget(self.folder_edit, 1)
        browse = make_button("Выбрать…", "folder", parent=folder_widget)
        browse.clicked.connect(self._choose_folder)
        folder_row.addWidget(browse)
        open_folder = make_button("Открыть", "external", flat=True, parent=folder_widget)
        open_folder.clicked.connect(self._open_download_folder)
        folder_row.addWidget(open_folder)
        form.addRow(self._label("Папка загрузок", card), folder_widget)

        template_widget = QWidget(card)
        template_layout = QVBoxLayout(template_widget)
        template_layout.setContentsMargins(0, 0, 0, 0)
        template_layout.setSpacing(5)
        self.template_edit = QLineEdit(template_widget)
        self.template_edit.textChanged.connect(lambda _: self._preview_timer.start())
        template_layout.addWidget(self.template_edit)
        self.preview_label = QLabel("", template_widget)
        self.preview_label.setObjectName("Faint")
        self.preview_label.setWordWrap(True)
        template_layout.addWidget(self.preview_label)
        form.addRow(self._label("Шаблон пути", card), template_widget)
        helper = self._helper(
            "Поля: {artist}, {album_artist}, {album}, {title}, {num}, {disc}, {year}, {genre}, "
            "{isrc}, {track_id}, {quality}. Например: {artist}/{album}/{num:02} - {title}",
            card,
        )
        form.addRow("", helper)

        self.quality_combo = QComboBox(card)
        for value in QUALITY_VALUES:
            self.quality_combo.addItem(QUALITY_LABELS[value], value)
        form.addRow(self._label("Качество", card), self.quality_combo)
        form.addRow(
            "",
            self._helper(
                "FLAC доступен с Яндекс Плюсом; без подписки приложение скачает MP3 320. "
                "Для треков без FLAC — тоже MP3.",
                card,
            ),
        )

        self.parallel_spin = QSpinBox(card)
        self.parallel_spin.setRange(1, 8)
        self.parallel_spin.setSuffix(" задач")
        form.addRow(self._label("Одновременных загрузок", card), self.parallel_spin)

        self.skip_check = QCheckBox("Пропускать файлы, которые уже существуют", card)
        form.addRow("", self.skip_check)
        self.skip_check.setToolTip(
            "Если файл с таким путём уже есть или трек был скачан ранее, задача будет пропущена."
        )

    def _build_tags_card(self) -> None:
        card, layout = self._card("Файлы и теги")
        self.tags_check = QCheckBox(
            "Записывать теги и обложку в MP3/FLAC (исполнитель, альбом, номер, ISRC)", card
        )
        self.cover_check = QCheckBox("Сохранять cover.jpg рядом с треком", card)
        self.lyrics_check = QCheckBox("Сохранять текст песни (.lrc с таймкодами или .txt)", card)
        layout.addWidget(self.tags_check)
        layout.addWidget(self.cover_check)
        layout.addWidget(self.lyrics_check)
        layout.addWidget(
            self._helper(
                "Теги и обложка записываются через mutagen. cover.jpg рядом с треком "
                "сохраняется отдельно. Если теги не поддерживаются, аудио всё равно сохраняется.",
                card,
            )
        )

    def _build_interface_card(self) -> None:
        card, layout = self._card("Интерфейс и диагностика")
        form = self._form(card)
        layout.addLayout(form)
        self.theme_combo = QComboBox(card)
        self.theme_combo.addItem("Тёмная", "dark")
        self.theme_combo.addItem("Светлая", "light")
        form.addRow(self._label("Тема", card), self.theme_combo)
        self.log_combo = QComboBox(card)
        for level in ("DEBUG", "INFO", "WARNING", "ERROR"):
            self.log_combo.addItem(level, level)
        form.addRow(self._label("Уровень логов", card), self.log_combo)
        form.addRow(
            "",
            self._helper(
                "Логи: ~/.local/state/ymdownloader/log/ymdownloader.log — без токена.",
                card,
            ),
        )

    def _build_cache_card(self) -> None:
        card, layout = self._card("Кэш и история")
        form = self._form(card)
        layout.addLayout(form)
        self.cache_spin = QSpinBox(card)
        self.cache_spin.setRange(32, 8192)
        self.cache_spin.setSuffix(" МБ")
        form.addRow(self._label("Максимальный размер кэша", card), self.cache_spin)
        self.ttl_spin = QSpinBox(card)
        self.ttl_spin.setRange(0, 24 * 30)
        self.ttl_spin.setSuffix(" ч")
        self.ttl_spin.setSpecialValueText("не кэшировать")
        form.addRow(self._label("Время жизни метаданных", card), self.ttl_spin)
        layout.addWidget(
            self._helper(
                "База истории и кэша: ~/.local/share/ymdownloader/db.sqlite. "
                "Очистка также удаляет историю скачанных файлов.",
                card,
            )
        )
        row = QHBoxLayout()
        self.cache_stats_label = QLabel("", card)
        self.cache_stats_label.setObjectName("Faint")
        self.cache_stats_label.setWordWrap(True)
        row.addWidget(self.cache_stats_label, 1)
        clear = make_button("Очистить кэш", "trash", danger=True, flat=True, parent=card)
        clear.clicked.connect(self._clear_cache)
        row.addWidget(clear)
        layout.addLayout(row)

    def _build_account_card(self) -> None:
        card, layout = self._card("Аккаунт Яндекс.Музыки")
        self.account_name = QLabel("", card)
        self.account_name.setStyleSheet("font-size: 15px; font-weight: 600;")
        layout.addWidget(self.account_name)
        self.account_meta = QLabel("", card)
        self.account_meta.setObjectName("Muted")
        self.account_meta.setWordWrap(True)
        layout.addWidget(self.account_meta)
        self.account_warning = QLabel("", card)
        self.account_warning.setObjectName("WarnBadge")
        self.account_warning.setWordWrap(True)
        self.account_warning.hide()
        layout.addWidget(self.account_warning)
        row = QHBoxLayout()
        self.refresh_button = make_button("Проверить аккаунт", "refresh", parent=card)
        self.refresh_button.clicked.connect(self._check_account)
        row.addWidget(self.refresh_button)
        self.login_button = make_button("Войти в аккаунт", "user", accent=True, parent=card)
        self.login_button.clicked.connect(self.loginRequested)
        row.addWidget(self.login_button)
        row.addStretch(1)
        self.logout_button = make_button("Выйти", "logout", danger=True, parent=card)
        self.logout_button.clicked.connect(self._logout)
        row.addWidget(self.logout_button)
        layout.addLayout(row)

    # ------------------------------------------------------------------ values
    def _load_values(self) -> None:
        cfg = self.ctx.config
        self.folder_edit.setText(cfg.download_dir)
        self.template_edit.setText(cfg.path_template)
        index = self.quality_combo.findData(cfg.quality)
        self.quality_combo.setCurrentIndex(max(0, index))
        self.parallel_spin.setValue(cfg.parallel)
        self.skip_check.setChecked(cfg.skip_existing)
        self.tags_check.setChecked(cfg.embed_tags)
        self.cover_check.setChecked(cfg.save_cover)
        self.lyrics_check.setChecked(cfg.save_lyrics)
        index = self.theme_combo.findData(cfg.theme)
        self.theme_combo.setCurrentIndex(max(0, index))
        index = self.log_combo.findData(cfg.log_level)
        self.log_combo.setCurrentIndex(max(0, index))
        self.cache_spin.setValue(cfg.cache_size_mb)
        self.ttl_spin.setValue(cfg.cache_ttl_hours)
        self.footer_status.setText("")
        self._update_preview()

    def _reset(self) -> None:
        self._load_values()
        self.ctx.notify("Изменения сброшены.", "info")

    def _update_preview(self) -> None:
        template = self.template_edit.text()
        valid, error = validate_template(template)
        if not valid:
            self.preview_label.setStyleSheet(f"color: {theme.current_colors()['danger']};")
            self.preview_label.setText(f"Ошибка шаблона: {error}")
            return
        try:
            path = render_path(template, _PREVIEW_TRACK, ".mp3", Path("/ym-preview"))
        except Exception as exc:
            self.preview_label.setStyleSheet(f"color: {theme.current_colors()['danger']};")
            self.preview_label.setText(f"Ошибка шаблона: {exc}")
            return
        preview = str(path).removeprefix("/ym-preview/")
        self.preview_label.setStyleSheet(f"color: {theme.current_colors()['muted']};")
        self.preview_label.setText(f"Пример: {preview}")

    def _choose_folder(self) -> None:
        current = Path(self.folder_edit.text()).expanduser()
        start = str(current if current.exists() else Path.home())
        folder = QFileDialog.getExistingDirectory(self, "Папка для загрузок", start)
        if folder:
            self.folder_edit.setText(folder)

    def _open_download_folder(self) -> None:
        path = Path(self.folder_edit.text()).expanduser()
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.ctx.notify(f"Не удалось открыть папку: {exc}", "error")
            return
        if not open_path(path):
            self.ctx.notify("Не удалось открыть папку в проводнике.", "error")

    # ------------------------------------------------------------------ save
    def _save(self) -> None:
        cfg = self.ctx.config
        folder_text = self.folder_edit.text().strip()
        if not folder_text:
            self.ctx.notify("Укажите папку загрузок.", "warning")
            return
        folder = Path(folder_text).expanduser()
        if folder.exists() and not folder.is_dir():
            self.ctx.notify("Путь загрузок указывает на файл, а не на папку.", "error")
            return
        try:
            folder.mkdir(parents=True, exist_ok=True)
            probe = folder / f".ym-write-test-{id(self)}"
            probe.write_bytes(b"")
            probe.unlink(missing_ok=True)
        except OSError as exc:
            self.ctx.notify(f"Папка недоступна для записи: {exc.strerror or exc}", "error")
            return
        template = self.template_edit.text().strip()
        valid, error = validate_template(template)
        if not valid:
            self.ctx.notify(f"Шаблон пути: {error}", "error")
            return

        old_theme = cfg.theme
        old_cache = cfg.cache_size_mb
        cfg.download_dir = str(folder)
        cfg.path_template = template
        cfg.quality = self.quality_combo.currentData()
        cfg.parallel = self.parallel_spin.value()
        cfg.skip_existing = self.skip_check.isChecked()
        cfg.embed_tags = self.tags_check.isChecked()
        cfg.save_cover = self.cover_check.isChecked()
        cfg.save_lyrics = self.lyrics_check.isChecked()
        cfg.theme = self.theme_combo.currentData()
        cfg.log_level = self.log_combo.currentData()
        cfg.cache_size_mb = self.cache_spin.value()
        cfg.cache_ttl_hours = self.ttl_spin.value()
        try:
            cfg.save()
        except OSError as exc:
            self.ctx.notify(f"Не удалось сохранить настройки: {exc}", "error")
            return
        set_level(cfg.log_level)
        self.ctx.queue.wake()
        self.ctx.cache.prune(cfg.cache_max_bytes)
        self.ctx.cover_store.prune(cfg.cache_max_bytes // 4)
        self.footer_status.setText("Настройки сохранены")
        self.ctx.notify("Настройки сохранены.", "success")
        self._update_cache_stats()
        if cfg.theme != old_theme:
            self.themeChanged.emit(cfg.theme)
        if cfg.cache_size_mb != old_cache:
            self._update_cache_stats()
        self.saved.emit()

    # ------------------------------------------------------------------ cache
    def _update_cache_stats(self) -> None:
        stats = self.ctx.cache.stats()
        cover_count, cover_bytes = self.ctx.cover_store.stats()
        self.cache_stats_label.setText(
            f"Метаданные: {stats['meta_count']} записей ({format_size(stats['meta_bytes'])}) · "
            f"Обложки: {cover_count} файлов ({format_size(cover_bytes)}) · "
            f"История: {stats['downloads_count']} {tracks_word(stats['downloads_count'])} "
            f"({format_size(stats['downloads_bytes'])})"
        )

    def _clear_cache(self) -> None:
        answer = QMessageBox.question(
            self,
            "Очистить кэш",
            "Удалить кэш метаданных, обложки и историю загрузок? Сами аудиофайлы останутся на диске.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.ctx.cache.meta_clear()
        self.ctx.cache.history_clear()
        self.ctx.cover_store.clear()
        self._update_cache_stats()
        self.cacheCleared.emit()
        self.ctx.notify("Кэш очищен.", "success")

    # ------------------------------------------------------------------ account
    def refresh_account(self) -> None:
        """Обновляет карточку аккаунта после входа/выхода в другом месте."""
        self._update_account()

    def _update_account(self) -> None:
        account = self.ctx.account
        if not self.ctx.is_authenticated:
            self.account_name.setText("Вы не вошли в аккаунт")
            self.account_meta.setText(
                "Войдите, чтобы скачивать треки, видеть лайки, плейлисты и фид."
            )
            self.account_warning.hide()
            self.refresh_button.hide()
            self.logout_button.hide()
            self.login_button.show()
            return
        self.account_name.setText(account.pretty_name)
        parts = []
        if account.login:
            parts.append(account.login)
        if account.region:
            parts.append(f"регион: {account.region}")
        if account.subscription_end:
            parts.append(f"подписка до {account.subscription_end[:10]}")
        self.account_meta.setText(" · ".join(parts) or "Аккаунт подключён")
        if account.has_plus:
            self.account_warning.hide()
            self.account_meta.setToolTip("Яндекс Плюс активен — доступен FLAC.")
        else:
            self.account_warning.setText(
                "Нет Яндекс Плюса: доступны только 30-секундные превью, FLAC недоступен."
            )
            self.account_warning.show()
        self.refresh_button.show()
        self.logout_button.show()
        self.login_button.hide()

    def _check_account(self) -> None:
        if self._account_task is not None and not self._account_task.done():
            return
        self.refresh_button.setEnabled(False)
        self.refresh_button.setText("Проверяю…")
        self._account_task = asyncio.ensure_future(self._check_account_async())

    async def _check_account_async(self) -> None:
        try:
            await self.ctx.refresh_account()
            self.ctx.notify("Аккаунт проверен.", "success")
        except asyncio.CancelledError:
            raise
        except UserError as exc:
            self.ctx.notify(exc.message, "error")
        except Exception as exc:
            log.exception("Проверка аккаунта не удалась")
            self.ctx.notify("Не удалось проверить аккаунт. Подробности в логе.", "error")
        finally:
            self.refresh_button.setEnabled(True)
            self.refresh_button.setText("Проверить аккаунт")
            self._update_account()

    def _logout(self) -> None:
        answer = QMessageBox.question(
            self,
            "Выйти из аккаунта",
            "Активные загрузки будут отменены, токен удалён с этого компьютера.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.ctx.logout()
        self._update_account()
        self.loggedOut.emit()

    def dispose(self) -> None:
        if self._account_task is not None:
            self._account_task.cancel()
