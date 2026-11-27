"""Logging setup: rotating file log plus optional in-app queue sink."""

from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path
from typing import Any

LOGGER_NAME = "gamevoicetyper"


def log_directory(base: Path) -> Path:
    """Prefer <app>/logs and fall back to ~/.gamevoicetyper/logs when read-only."""
    candidate = base / "logs"
    try:
        candidate.mkdir(parents=True, exist_ok=True)
        probe = candidate / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return candidate
    except OSError:
        fallback = Path.home() / ".gamevoicetyper" / "logs"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback


class QueueLogHandler(logging.Handler):
    """Pushes formatted records into a queue consumed by the Tk main loop."""

    def __init__(self, sink: Any) -> None:
        super().__init__()
        self._sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self._sink.put(self.format(record))
        except Exception:
            pass


def setup_logging(
    level: int = logging.INFO,
    directory: Path | None = None,
    queue_sink: Any = None,
    log_name: str = "GameVoiceTyper.log",
) -> Path | None:
    root = logging.getLogger()
    root.setLevel(level)
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")

    file_path: Path | None = None
    if directory is not None:
        try:
            directory.mkdir(parents=True, exist_ok=True)
            file_path = directory / log_name
            file_handler = logging.handlers.RotatingFileHandler(
                file_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
            )
            file_handler.setFormatter(formatter)
            root.addHandler(file_handler)
        except OSError:
            file_path = None

    # A windowed (--windowed) build has no stdout at all.
    if sys.stdout is not None and sys.stderr is not None:
        console = logging.StreamHandler()
        console.setFormatter(formatter)
        root.addHandler(console)

    if queue_sink is not None:
        gui_handler = QueueLogHandler(queue_sink)
        gui_handler.setFormatter(logging.Formatter("%(asctime)s  %(message)s", "%H:%M:%S"))
        root.addHandler(gui_handler)

    return file_path
