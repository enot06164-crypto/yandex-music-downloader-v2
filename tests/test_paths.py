"""Атомарная запись конфигурации: уникальные tmp-файлы при параллельных писателях."""

from __future__ import annotations

import threading
from pathlib import Path

from ymdownloader.paths import atomic_write_text


def test_parallel_writers_do_not_lose_data(tmp_path: Path) -> None:
    """Три потока пишут один файл — итог всегда одна из полных записей.

    Фиксированное имя .tmp-{pid} ломало параллельных писателей: потоки
    перезаписывали tmp друг друга и os.replace падал или сохранял смесь.
    """
    target = tmp_path / "config.json"
    results: list[str] = []
    errors: list[Exception] = []
    lock = threading.Lock()

    def writer(tag: str) -> None:
        try:
            for iteration in range(20):
                text = f'{{"writer": "{tag}", "iteration": {iteration}}}'
                atomic_write_text(target, text)
                with lock:
                    results.append(text)
        except Exception as exc:  # noqa: BLE001
            with lock:
                errors.append(exc)

    threads = [threading.Thread(target=writer, args=(tag,)) for tag in ("a", "b", "c")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert errors == []
    content = target.read_text(encoding="utf-8")
    assert content in results, f"смесь параллельных записей: {content!r}"
    leftovers = [p.name for p in tmp_path.iterdir() if ".tmp-" in p.name]
    assert leftovers == []
