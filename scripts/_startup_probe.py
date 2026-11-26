"""Точка входа для замера холодного старта (запускается bench.py в подпроцессе)."""

from __future__ import annotations

import os
import resource
import sys
import tempfile
import time
from pathlib import Path

_T0 = time.perf_counter()

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault(
    "QT_LOGGING_RULES", "qt.network.*=false;qt.qpa.*=false;qt.gui.*=false"
)
_ROOT = Path(tempfile.mkdtemp(prefix="ymstart-"))
os.environ["XDG_CONFIG_HOME"] = str(_ROOT / "config")
os.environ["XDG_DATA_HOME"] = str(_ROOT / "data")
os.environ["XDG_STATE_HOME"] = str(_ROOT / "state")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtWidgets import QApplication  # noqa: E402

from ymdownloader import paths  # noqa: E402
from ymdownloader.config import Config  # noqa: E402
from ymdownloader.context import AppContext  # noqa: E402
from ymdownloader.ui import theme  # noqa: E402
from ymdownloader.ui.main_window import MainWindow  # noqa: E402

app = QApplication(sys.argv)
theme.apply_theme(app, "dark")
config = Config.load(paths.CONFIG_FILE).normalize()
ctx = AppContext(config)
window = MainWindow(ctx)
window.resize(1180, 760)
window.show()
app.processEvents()

elapsed_ms = (time.perf_counter() - _T0) * 1000
rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
print(f"cold_start_ms={elapsed_ms:.0f}")
print(f"rss_mb={rss_mb:.1f}")
print(f"page={type(window._current_page).__name__}")
ctx.cache.close()
window.deleteLater()
app.processEvents()
