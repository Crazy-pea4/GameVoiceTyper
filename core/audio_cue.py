"""Asynchronous, overlay-free status feedback."""

from __future__ import annotations

import logging
import queue
import threading

logger = logging.getLogger(__name__)

try:
    import winsound
except ImportError:  # Allows configuration/provider tests off Windows.
    winsound = None


class AudioCue:
    """Serialize short beeps on one daemon thread; never block mouse callbacks."""

    CUES = {
        # "Deng-ding": two rising notes, played only when recording really starts.
        "start": ((523, 80), (784, 120)),
        "success": ((1175, 55), (1568, 75)),
        "error": ((220, 180),),
        "cancel": ((520, 55),),
        "pause": ((440, 70),),
        "resume": ((880, 70),),
        "reload": ((740, 45), (988, 60)),
    }

    def __init__(self) -> None:
        self._queue: queue.Queue = queue.Queue()
        self._closed = threading.Event()
        self._thread = threading.Thread(target=self._run, name="audio-cue", daemon=True)
        self._thread.start()

    def play(self, name: str) -> None:
        if not self._closed.is_set() and name in self.CUES:
            self._queue.put_nowait(name)

    def _run(self) -> None:
        while True:
            name = self._queue.get()
            if name is None:
                return
            if winsound is None:
                continue
            try:
                for frequency, duration_ms in self.CUES[name]:
                    winsound.Beep(frequency, duration_ms)
            except Exception:
                logger.exception("播放提示音失败")

    def close(self) -> None:
        if not self._closed.is_set():
            self._closed.set()
            self._queue.put(None)
            self._thread.join(timeout=1.0)
