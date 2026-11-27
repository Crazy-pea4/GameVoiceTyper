"""Read-only foreground window detection. No process handles are opened."""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)


def get_foreground_window_title() -> str:
    """Return only the foreground window title via GetForegroundWindow/GetWindowTextW."""
    if os.name != "nt":
        return ""

    import ctypes
    from ctypes import wintypes

    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int

        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(length + 1)
        if user32.GetWindowTextW(hwnd, buffer, len(buffer)) == 0:
            return ""
        return buffer.value
    except Exception:
        logger.exception("读取前台窗口标题失败")
        return ""


def detect_game(window_title: str, games: dict, fallback_game: str = "generic",
                restrict_to_known_games: bool = False) -> tuple[str | None, dict | None]:
    """Case-insensitive substring matching; no executable/process inspection."""
    normalized_title = window_title.strip().casefold()
    if normalized_title:
        for game_name, game in games.items():
            for configured_title in game.get("window_titles", []):
                if configured_title.strip() and configured_title.strip().casefold() in normalized_title:
                    return game_name, game

    if restrict_to_known_games:
        return None, None
    fallback = games.get(fallback_game)
    return (fallback_game, fallback) if fallback is not None else (None, None)
