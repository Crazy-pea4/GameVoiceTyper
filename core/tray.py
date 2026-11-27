"""System tray icon and menu shared by the GUI and headless entry points."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path
from typing import Callable

import pystray
from PIL import Image, ImageDraw

logger = logging.getLogger(__name__)


def icon_image() -> Image.Image:
    image = Image.new("RGBA", (64, 64), (24, 32, 44, 255))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((23, 9, 41, 39), radius=9, fill=(74, 194, 255, 255))
    draw.arc((16, 24, 48, 51), start=0, end=180, fill=(240, 248, 255, 255), width=4)
    draw.line((32, 49, 32, 57), fill=(240, 248, 255, 255), width=4)
    draw.line((22, 57, 42, 57), fill=(240, 248, 255, 255), width=4)
    return image


def open_in_editor(path: Path) -> None:
    try:
        if os.name == "nt":
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception:
        logger.exception("无法打开文件: %s", path)


def create_tray(
    app,
    config_path: Path,
    on_open_settings: Callable[[], None] | None = None,
    log_path: Path | None = None,
) -> pystray.Icon:
    """Build the tray icon. Menu callbacks must be cheap and thread-safe."""

    def toggle_pause(_icon=None, _item=None) -> None:
        app.toggle_pause()

    def reload_config(_icon=None, _item=None) -> None:
        app.reload_config()

    def open_config(_icon=None, _item=None) -> None:
        if config_path.exists():
            open_in_editor(config_path)

    def open_log(_icon=None, _item=None) -> None:
        if log_path is not None and log_path.exists():
            open_in_editor(log_path)

    def quit_app(icon: pystray.Icon, _item=None) -> None:
        icon.stop()
        app.shutdown()

    items: list = []
    if on_open_settings is not None:
        items.append(pystray.MenuItem("打开设置", lambda *_: on_open_settings(), default=True))
        items.append(pystray.Menu.SEPARATOR)
    items.extend(
        [
            pystray.MenuItem(
                lambda _item: "恢复监听" if app.is_paused else "暂停监听", toggle_pause
            ),
            pystray.MenuItem("重载配置", reload_config),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("打开 config.yaml", open_config),
            pystray.MenuItem("打开日志", open_log),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("退出", quit_app),
        ]
    )
    icon = pystray.Icon("GameVoiceTyper", icon_image(), "GameVoiceTyper - 监听中", pystray.Menu(*items))
    app.set_tray_icon(icon)
    return icon
