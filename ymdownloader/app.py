"""Точка входа приложения: Qt, qasync, тема и главное окно."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys

import qasync
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from . import __app_name__, __version__, paths
from .config import Config
from .context import AppContext
from .logging_setup import setup_logging
from .ui import icons, theme
from .ui.main_window import MainWindow

log = logging.getLogger(__name__)


def _install_excepthook(window: MainWindow) -> None:
    def hook(exc_type, exc_value, exc_tb) -> None:
        log.error("Необработанное исключение", exc_info=(exc_type, exc_value, exc_tb))
        try:
            window.ctx.notify(
                "Произошла непредвиденная ошибка. Подробности записаны в лог.",
                "error",
            )
        except Exception:
            pass

    sys.excepthook = hook


def _install_async_exception_handler(loop: asyncio.AbstractEventLoop) -> None:
    def handler(_loop, context) -> None:
        exception = context.get("exception")
        message = context.get("message") or "Необработанная ошибка в асинхронной задаче"
        if exception is not None:
            log.error("%s: %s", message, exception, exc_info=exception)
        else:
            log.error("%s", message)

    loop.set_exception_handler(handler)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv if argv is None else argv)
    try:
        paths.ensure_dirs()
        config = Config.load()
        log_file = setup_logging(config.log_level)
        log.info("Запуск %s %s, лог: %s", __app_name__, __version__, log_file)

        QApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
        )
        app = QApplication(argv)
        QApplication.setApplicationName(__app_name__)
        QApplication.setOrganizationName(__app_name__)
        QApplication.setApplicationVersion(__version__)
        QApplication.setDesktopFileName(paths.APP_NAME)
        app.setQuitOnLastWindowClosed(True)
        icons.clear_cache()
        theme.apply_theme(app, config.theme)
        app.setWindowIcon(icons.app_icon())

        loop = qasync.QEventLoop(app)
        asyncio.set_event_loop(loop)
        _install_async_exception_handler(loop)

        ctx = AppContext(config)
        ctx.preload_token()
        window = MainWindow(ctx)
        _install_excepthook(window)
        window.show()

        def _bootstrap() -> None:
            asyncio.ensure_future(window.bootstrap())

        QTimer.singleShot(0, _bootstrap)

        def _on_sigint(*_args) -> None:
            log.info("Получен SIGINT, завершаю работу")
            window.close()

        try:
            signal.signal(signal.SIGINT, _on_sigint)
        except (ValueError, OSError):
            pass

        with loop:
            loop.run_forever()
        return 0
    except Exception:
        log.exception("Критическая ошибка запуска приложения")
        try:
            instance = QApplication.instance()
            if instance is not None:
                QMessageBox.critical(
                    None,
                    __app_name__,
                    "Не удалось запустить приложение.\n"
                    f"Подробности записаны в лог: {paths.LOG_FILE}",
                )
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    import sys
    sys.exit(main())


__all__ = ["main"]
