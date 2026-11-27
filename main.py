"""GameVoiceTyper Windows entry point: push-to-talk, ASR, GUI/tray, chat injection."""

from __future__ import annotations

import argparse
import copy
import ctypes
import itertools
import logging
import os
import queue
import shutil
import signal
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import sounddevice as sd
from pynput import mouse

from core.audio_cue import AudioCue
from core.config import ConfigError, load_config
from core.input_injector import InputInjector
from core.logging_setup import log_directory, setup_logging
from core.text_processor import apply_replacements
from core.tray import create_tray
from core.window_detector import detect_game, get_foreground_window_title
from providers import create_provider

logger = logging.getLogger(__name__)


def application_dir() -> Path:
    """In one-file builds config.yaml lives beside the exe, not in _MEIPASS."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


@dataclass
class VoiceSession:
    session_id: int
    channel: str
    pressed_at: float
    config: dict
    released: threading.Event = field(default_factory=threading.Event)
    discard: threading.Event = field(default_factory=threading.Event)
    recording_started: threading.Event = field(default_factory=threading.Event)
    recording_started_at: float | None = None
    thread: threading.Thread | None = None


class GameVoiceTyper:
    def __init__(self, config_path: Path) -> None:
        self._config_path = config_path
        self._config = load_config(config_path)
        self._config_lock = threading.RLock()
        self._session_lock = threading.Lock()
        self._session: VoiceSession | None = None
        self._session_ids = itertools.count(1)
        self._paused = threading.Event()
        self._stopping = threading.Event()
        self._shutdown_done = threading.Event()
        self._icon = None
        self._status_listener: Callable[[str], None] | None = None
        self._cues = AudioCue()
        self._injector = InputInjector()

        # suppress=False is mandatory: native X1/X2 events always pass through.
        self._mouse_listener = mouse.Listener(on_click=self._on_click, suppress=False)

    @property
    def is_paused(self) -> bool:
        return self._paused.is_set()

    @property
    def config(self) -> dict:
        return self._config_snapshot()

    def set_status_listener(self, listener: Callable[[str], None] | None) -> None:
        """The GUI registers a thread-safe sink; called from worker threads."""
        self._status_listener = listener

    def set_tray_icon(self, icon) -> None:
        self._icon = icon

    def play_cue(self, name: str) -> None:
        self._cues.play(name)

    def _notify(self, text: str) -> None:
        listener = getattr(self, "_status_listener", None)
        if listener is None:
            return
        try:
            listener(text)
        except Exception:
            logger.debug("状态回调失败", exc_info=True)

    def _config_snapshot(self) -> dict:
        with self._config_lock:
            return copy.deepcopy(self._config)

    def _channel_for_button(self, button: mouse.Button, config: dict) -> str | None:
        for channel in ("team", "all"):
            configured_value = config["hotkeys"].get(channel)
            if configured_value is None:
                continue
            configured_name = str(configured_value).lower()
            configured_button = getattr(mouse.Button, configured_name, None)
            if configured_button is not None and button == configured_button:
                return channel
        return None

    def _on_click(self, _x: int, _y: int, button: mouse.Button, pressed: bool) -> None:
        """Return immediately; no cloud, audio-device, or keyboard work runs here."""
        if self._stopping.is_set():
            return
        try:
            if pressed:
                config = self._config_snapshot()
                channel = self._channel_for_button(button, config)
                if channel is not None:
                    self._start_session(channel, config)
                return

            # Release against the press-time snapshot: reloading swapped hotkeys
            # while held must not leave the original session recording.
            with self._session_lock:
                session = self._session
                if session is None:
                    return
                configured_name = str(session.config["hotkeys"][session.channel]).lower()
                configured_button = getattr(mouse.Button, configured_name, None)
                channel = session.channel if button == configured_button else None
            if channel is not None:
                self._release_session(channel)
        except Exception:
            logger.exception("处理鼠标侧键事件失败")

    def _start_session(self, channel: str, config: dict) -> None:
        if self.is_paused or self._stopping.is_set():
            return
        with self._session_lock:
            if self._session is not None:
                logger.debug("上一段语音仍在处理，忽略新的按下事件")
                return
            session = VoiceSession(
                session_id=next(self._session_ids),
                channel=channel,
                pressed_at=time.monotonic(),
                config=config,
            )
            worker = threading.Thread(
                target=self._run_session,
                args=(session,),
                name=f"voice-session-{session.session_id}",
                daemon=True,
            )
            session.thread = worker
            self._session = session
            worker.start()
        delay = float(config["hotkeys"].get("hold_to_start_seconds", 2.0))
        logger.info("侧键已按下，按住 %.1f 秒后开始录音，频道=%s", delay, channel)
        self._notify(f"已按住，保持 {delay:.1f} 秒后开始录音…")

    def _release_session(self, channel: str) -> None:
        with self._session_lock:
            session = self._session
            if session is None or session.channel != channel or session.released.is_set():
                return
            held_seconds = time.monotonic() - session.pressed_at
            session.released.set()
            if not session.recording_started.is_set():
                # Cancel while still waiting; no microphone or cloud session was started.
                session.discard.set()
                logger.info("未达到开始录音的按住时长，已取消，按键时长 %.3fs", held_seconds)
                self._notify("已取消：按住时间不足")
            else:
                logger.info("结束录音，按键总时长 %.3fs", held_seconds)
                self._notify("识别中…")

    def _wait_until_recording_start(self, session: VoiceSession) -> bool:
        """Wait without opening audio/network resources, then atomically start or cancel."""
        delay = float(session.config["hotkeys"].get("hold_to_start_seconds", 2.0))
        if session.released.wait(timeout=delay):
            return False

        # The same lock is used by release, so early release and recording start
        # cannot both win. The maximum recording duration starts here, not at key-down.
        with self._session_lock:
            if (
                session.discard.is_set()
                or session.released.is_set()
                or self._stopping.is_set()
                or self.is_paused
                or self._session is not session
            ):
                return False
            session.recording_started.set()
            session.recording_started_at = time.monotonic()

        self._cues.play("start")
        logger.info("开始录音，频道=%s", session.channel)
        self._notify("录音中，松开结束")
        return True

    def _run_session(self, session: VoiceSession) -> None:
        provider = None
        stream = None
        audio_queue: queue.Queue[bytes] = queue.Queue(maxsize=2048)

        def audio_callback(indata, _frames, _time_info, status) -> None:
            if status:
                logger.debug("音频采集状态: %s", status)
            if session.released.is_set() or session.discard.is_set() or self._stopping.is_set():
                return
            try:
                audio_queue.put_nowait(bytes(indata))
            except queue.Full:
                logger.warning("音频缓冲队列已满，丢弃一个分片")

        try:
            if not self._wait_until_recording_start(session):
                return
            if session.released.is_set():
                return

            provider = create_provider(session.config)
            audio_config = session.config["audio"]
            sample_rate = int(audio_config["sample_rate"])
            chunk_frames = int(sample_rate * int(audio_config["chunk_ms"]) / 1000)

            # Start capture before connecting. Audio spoken during WebSocket setup is buffered.
            stream = sd.RawInputStream(
                samplerate=sample_rate,
                blocksize=chunk_frames,
                device=audio_config.get("device"),
                channels=1,
                dtype="int16",
                callback=audio_callback,
            )
            stream.start()
            provider.start()

            if session.discard.is_set() or self._stopping.is_set():
                return

            sent_chunks = self._pump_audio(session, provider, audio_queue)

            # Close the microphone before waiting for a cloud response.
            try:
                stream.stop()
                stream.close()
            finally:
                stream = None

            if session.discard.is_set() or self._stopping.is_set():
                return
            if sent_chunks == 0:
                if session.released.is_set():
                    logger.info("没有采集到音频分片，取消本次发送")
                    return
                logger.warning("没有采集到音频分片")
                self._cues.play("error")
                self._notify("没有采集到声音")
                return

            text = provider.stop()
            if session.discard.is_set() or self._stopping.is_set() or self.is_paused:
                return

            text = apply_replacements(text, session.config.get("replacements", {}))
            if not text:
                logger.info("识别结果为空，不执行上屏")
                self._cues.play("error")
                self._notify("没听清，未发送")
                return

            window_title = get_foreground_window_title()
            game_name, game = detect_game(
                window_title,
                session.config["games"],
                fallback_game=str(session.config["app"].get("fallback_game", "generic")),
                restrict_to_known_games=bool(session.config["app"].get("restrict_to_known_games", False)),
            )
            if game is None or game_name is None:
                logger.warning("前台窗口不在允许列表中，取消上屏: %r", window_title)
                self._cues.play("error")
                self._notify("当前窗口不在允许列表，未发送")
                return

            chat_config = game["channels"][session.channel]
            self._injector.send_text(text, chat_config, session.config["macro"])
            metrics = getattr(provider, "metrics", {})
            logger.info(
                "上屏完成：游戏=%s，频道=%s，字数=%d，窗口=%r，ASR指标=%s",
                game_name,
                session.channel,
                len(text),
                window_title,
                metrics,
            )
            self._cues.play("success")
            self._notify(f"已发送 · {len(text)} 字")
        except Exception as exc:
            if not session.discard.is_set() and not self._stopping.is_set():
                logger.error("语音会话失败: %s", exc, exc_info=True)
                self._cues.play("error")
                self._notify("识别或上屏失败，详见日志")
        finally:
            if stream is not None:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    logger.debug("关闭音频流时出现异常", exc_info=True)
            if provider is not None:
                provider.cancel()
            with self._session_lock:
                if self._session is session:
                    self._session = None

    def _pump_audio(self, session: VoiceSession, provider, audio_queue: queue.Queue[bytes]) -> int:
        sent_chunks = 0
        maximum = float(session.config["audio"]["max_recording_seconds"])
        while True:
            if session.discard.is_set() or self._stopping.is_set():
                return sent_chunks
            started_at = session.recording_started_at or session.pressed_at
            if not session.released.is_set() and time.monotonic() - started_at >= maximum:
                session.released.set()
                logger.info("达到最长录音时间 %.1fs，自动结束", maximum)

            try:
                pcm_data = audio_queue.get(timeout=0.025)
            except queue.Empty:
                if session.released.is_set():
                    return sent_chunks
                continue

            provider.send_audio_frame(pcm_data)
            sent_chunks += 1

    def _refresh_tray(self) -> None:
        if self._icon is not None:
            state = "已暂停" if self.is_paused else "监听中"
            self._icon.title = f"GameVoiceTyper - {state}"

    def toggle_pause(self, _icon=None, _item=None) -> None:
        if self._stopping.is_set():
            return
        if self.is_paused:
            self._paused.clear()
            self._cues.play("resume")
            logger.info("已恢复鼠标侧键监听")
        else:
            self._paused.set()
            with self._session_lock:
                session = self._session
                if session is not None:
                    session.discard.set()
                    session.released.set()
            self._cues.play("pause")
            logger.info("已暂停监听，并丢弃当前会话")
        self._refresh_tray()

    def reload_config(self, _icon=None, _item=None) -> bool:
        try:
            new_config = load_config(self._config_path)
        except ConfigError as exc:
            logger.error("配置重载失败，继续沿用旧配置: %s", exc)
            self._cues.play("error")
            return False
        with self._config_lock:
            self._config = new_config
        self._cues.play("reload")
        logger.info("配置已重载；当前会话不受影响，新配置从下次按键生效")
        return True

    def start(self) -> None:
        """Begin listening only; the caller owns the tray icon and event loop."""
        self._mouse_listener.start()

    def run(self) -> None:
        """Headless mode: this thread becomes the tray message loop."""
        self.start()
        icon = create_tray(self, self._config_path, log_path=log_directory(self._config_path.parent) / "GameVoiceTyper.log")
        try:
            icon.run()
        finally:
            self.shutdown()

    def shutdown(self, _icon=None, _item=None) -> None:
        if self._shutdown_done.is_set():
            return
        self._shutdown_done.set()
        self._stopping.set()
        self._paused.set()
        with self._session_lock:
            session = self._session
            if session is not None:
                session.discard.set()
                session.released.set()
        try:
            self._mouse_listener.stop()
        except Exception:
            logger.debug("停止鼠标监听时出现异常", exc_info=True)
        if session is not None and session.thread is not None and session.thread is not threading.current_thread():
            session.thread.join(timeout=2.0)
        if self._icon is not None:
            self._icon.stop()
        self._cues.close()
        logger.info("GameVoiceTyper 已退出")


def _is_windows_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _resolve_config_path(explicit: Path | None) -> Path:
    """One-file builds carry a default config.yaml that is copied beside the exe."""
    if explicit is not None:
        return explicit.expanduser().resolve()

    preferred = application_dir() / "config.yaml"
    if preferred.exists():
        return preferred

    bundled = Path(getattr(sys, "_MEIPASS", application_dir())) / "config.yaml"
    if not bundled.exists():
        return preferred
    for target in (
        preferred,
        Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "GameVoiceTyper" / "config.yaml",
    ):
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(bundled, target)
            return target
        except OSError:
            continue
    return preferred


def _show_error_dialog(title: str, message: str) -> None:
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(title, message)
        root.destroy()
    except Exception:
        logger.debug("无法显示错误对话框", exc_info=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="游戏内低延迟语音转文字工具（Windows）")
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    parser.add_argument("--headless", action="store_true", help="不显示设置窗口，只保留托盘图标")
    parser.add_argument("--minimized", action="store_true", help="启动后直接最小化到托盘")
    args = parser.parse_args()

    if os.name != "nt":
        print("GameVoiceTyper 仅支持 Windows 10/11（当前系统不是 Windows）。", file=sys.stderr)
        return 1

    config_path = _resolve_config_path(args.config)
    gui_module = None
    if not args.headless:
        try:
            import gui as gui_module  # noqa: F401  (import here so headless never needs Tk)
        except Exception:
            logger.warning("图形界面不可用，回退到托盘模式", exc_info=True)
            gui_module = None

    setup_logging(
        getattr(logging, args.log_level),
        log_directory(config_path.parent),
        queue_sink=gui_module.LOG_QUEUE if gui_module is not None else None,
    )

    try:
        app = GameVoiceTyper(config_path)
    except ConfigError as exc:
        logger.error("启动失败: %s", exc)
        _show_error_dialog("GameVoiceTyper 启动失败", f"{exc}\n\n配置文件：{config_path}")
        return 2

    config = app.config
    api_key_env = str(config["asr"].get("api_key_env", "DASHSCOPE_API_KEY"))
    if not os.getenv(api_key_env) and not config["asr"].get("api_key"):
        logger.warning("尚未配置百炼 API Key；请在设置窗口中填写，否则无法识别")

    if not _is_windows_admin():
        logger.info("当前不是管理员权限；若游戏以管理员运行，本工具也必须以管理员身份重启")

    hotkey_button = str(config["hotkeys"].get("team", "x2")).upper()
    start_delay = float(config["hotkeys"].get("hold_to_start_seconds", 2.0))
    logger.info(
        "GameVoiceTyper 已启动：按住 %s %.1f 秒开始录音，松开结束",
        hotkey_button,
        start_delay,
    )

    def handle_signal(_signum, _frame) -> None:
        app.shutdown()

    try:
        signal.signal(signal.SIGINT, handle_signal)
        signal.signal(signal.SIGTERM, handle_signal)
    except (ValueError, OSError):
        logger.debug("无法注册信号处理器", exc_info=True)

    if gui_module is not None:
        app.start()
        try:
            return gui_module.launch(app, config_path, start_hidden=args.minimized)
        finally:
            app.shutdown()

    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
