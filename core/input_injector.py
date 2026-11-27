"""Clipboard-safe text injection with randomized human-like key timing."""

from __future__ import annotations

import logging
import random
import threading
import time
from typing import Callable

logger = logging.getLogger(__name__)


class InputInjectionError(RuntimeError):
    """Text or clipboard injection failed."""


def _default_key_resolver(key_name: str):
    from pynput.keyboard import Key, KeyCode

    normalized = key_name.strip().lower()
    aliases = {
        "control": "ctrl",
        "ctrl": "ctrl_l",
        "shift": "shift",
        "alt": "alt_l",
        "win": "cmd",
        "windows": "cmd",
        "return": "enter",
        "escape": "esc",
    }
    normalized = aliases.get(normalized, normalized)
    if len(normalized) == 1:
        return KeyCode.from_char(normalized)
    try:
        return Key[normalized]
    except KeyError as exc:
        raise InputInjectionError(f"不支持的按键名称: {key_name}") from exc


class InputInjector:
    """Serialize all macros so two releases cannot corrupt the clipboard."""

    def __init__(
        self,
        keyboard=None,
        clipboard=None,
        key_resolver: Callable[[str], object] | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        uniform: Callable[[float, float], float] = random.uniform,
    ) -> None:
        if keyboard is None:
            from pynput.keyboard import Controller

            keyboard = Controller()
        if clipboard is None:
            import pyperclip

            clipboard = pyperclip

        self._keyboard = keyboard
        self._clipboard = clipboard
        self._key_resolver = key_resolver or _default_key_resolver
        self._sleep = sleeper
        self._uniform = uniform
        self._lock = threading.Lock()

    def _hold_delay(self, macro_config: dict) -> None:
        low, high = macro_config.get("key_hold_ms", [10, 20])
        self._sleep(self._uniform(float(low), float(high)) / 1000.0)

    def _step_delay(self, macro_config: dict) -> None:
        low, high = macro_config.get("step_delay_ms", [35, 75])
        self._sleep(self._uniform(float(low), float(high)) / 1000.0)

    def _tap_combo(self, combo: str, macro_config: dict) -> None:
        key_names = [part.strip() for part in combo.split("+") if part.strip()]
        if not key_names:
            raise InputInjectionError("按键组合不能为空")
        keys = [self._key_resolver(name) for name in key_names]
        pressed = []
        try:
            for key in keys:
                self._keyboard.press(key)
                pressed.append(key)
                self._hold_delay(macro_config)
        finally:
            for index, key in enumerate(reversed(pressed)):
                self._keyboard.release(key)
                if index < len(pressed) - 1:
                    self._hold_delay(macro_config)

    def send_text(self, text: str, chat_config: dict, macro_config: dict) -> None:
        """Paste whole text; never type Chinese character-by-character."""
        clean_text = text.strip()
        if not clean_text:
            return
        payload = f"{chat_config.get('prefix', '')}{clean_text}{chat_config.get('suffix', '')}"

        with self._lock:
            try:
                original_clipboard = self._clipboard.paste()
            except Exception as exc:
                raise InputInjectionError(f"无法备份原剪贴板，已取消上屏: {exc}") from exc

            clipboard_touched = False
            try:
                clipboard_touched = True
                self._clipboard.copy(payload)
                self._tap_combo(str(chat_config["open_chat"]), macro_config)
                self._step_delay(macro_config)
                self._tap_combo(str(macro_config.get("paste_hotkey", "ctrl+v")), macro_config)
                self._step_delay(macro_config)
                self._tap_combo(str(chat_config.get("send_key", "enter")), macro_config)
            except Exception as exc:
                if isinstance(exc, InputInjectionError):
                    raise
                raise InputInjectionError(f"游戏聊天上屏失败: {exc}") from exc
            finally:
                if clipboard_touched:
                    self._step_delay(macro_config)
                    try:
                        self._clipboard.copy(original_clipboard)
                    except Exception as exc:
                        logger.error("原剪贴板恢复失败", exc_info=True)
                        raise InputInjectionError(f"原剪贴板恢复失败: {exc}") from exc
