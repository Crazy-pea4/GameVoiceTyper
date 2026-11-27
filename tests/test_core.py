from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import main as entrypoint
from core.audio_cue import AudioCue
from core.config import (
    ConfigError,
    load_api_key,
    load_config,
    save_api_key,
    save_config,
    validate_config,
)
from core.input_injector import InputInjectionError, InputInjector
from core.text_processor import apply_replacements
from core.window_detector import detect_game
from providers.aliyun_asr import AliyunASRProvider, RecognitionAccumulator
from providers.base import ASRError

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class ConfigPersistenceTests(unittest.TestCase):
    def _temp_config(self, directory: str) -> Path:
        path = Path(directory) / "config.yaml"
        path.write_text((PROJECT_ROOT / "config.yaml").read_text(encoding="utf-8"), encoding="utf-8")
        return path

    def test_save_and_reload_round_trip(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self._temp_config(directory)
            config = load_config(path)
            config["hotkeys"]["team"] = "middle"
            config["hotkeys"]["all"] = "x1"
            config["hotkeys"]["hold_to_start_seconds"] = 1.5
            save_config(config, path)

            reloaded = load_config(path)
            self.assertEqual(reloaded["hotkeys"]["team"], "middle")
            self.assertEqual(reloaded["hotkeys"]["all"], "x1")
            self.assertEqual(reloaded["hotkeys"]["hold_to_start_seconds"], 1.5)
            self.assertEqual(reloaded["games"]["overwatch"]["channels"]["team"]["open_chat"], "enter")
            self.assertTrue(path.with_suffix(".yaml.bak").exists())
            self.assertIn("hotkeys:", path.read_text(encoding="utf-8"))

    def test_api_key_lives_in_secrets_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = self._temp_config(directory)
            save_config(load_config(path), path)
            save_api_key(path, "sk-test-123")
            self.assertNotIn("sk-test-123", path.read_text(encoding="utf-8"))
            self.assertEqual(load_api_key(path), "sk-test-123")
            self.assertEqual(load_config(path)["asr"]["api_key"], "sk-test-123")

            save_api_key(path, "")
            self.assertFalse((Path(directory) / "secrets.yaml").exists())
            self.assertEqual(load_config(path)["asr"]["api_key"], "")

    def test_duplicate_hotkey_binding_is_rejected(self) -> None:
        config = load_config(PROJECT_ROOT / "config.yaml")
        config["hotkeys"]["all"] = "x2"
        with self.assertRaises(ConfigError):
            validate_config(config)


class ConfigAndWindowTests(unittest.TestCase):
    def test_default_config_loads(self) -> None:
        config = load_config(PROJECT_ROOT / "config.yaml")
        self.assertEqual(config["audio"]["sample_rate"], 16000)
        self.assertEqual(config["audio"]["chunk_ms"], 50)
        self.assertEqual(config["hotkeys"]["team"], "x2")
        self.assertIsNone(config["hotkeys"]["all"])
        self.assertEqual(config["hotkeys"]["hold_to_start_seconds"], 2.0)
        self.assertGreater(AudioCue.CUES["start"][1][0], AudioCue.CUES["start"][0][0])
        self.assertEqual(config["games"]["cs2"]["channels"]["team"]["open_chat"], "u")
        overwatch = config["games"]["overwatch"]["channels"]
        for channel in ("team", "all"):
            self.assertEqual(overwatch[channel]["open_chat"], "enter")
            self.assertEqual(overwatch[channel]["send_key"], "enter")
            self.assertEqual(overwatch[channel]["prefix"], "")

    def test_window_match_and_fallback(self) -> None:
        config = load_config(PROJECT_ROOT / "config.yaml")
        name, _game = detect_game("Counter-Strike 2 - Match", config["games"])
        self.assertEqual(name, "cs2")
        name, _game = detect_game("Overwatch 2", config["games"])
        self.assertEqual(name, "overwatch")
        name, _game = detect_game("Some Other Window", config["games"])
        self.assertEqual(name, "generic")
        name, game = detect_game(
            "Some Other Window", config["games"], restrict_to_known_games=True
        )
        self.assertIsNone(name)
        self.assertIsNone(game)

    def test_literal_replacements_are_longest_first(self) -> None:
        self.assertEqual(
            apply_replacements(" 盲森和瑞文 ", {"盲森": "盲僧", "瑞文": "锐雯"}),
            "盲僧和锐雯",
        )
        self.assertEqual(apply_replacements("abcd", {"ab": "X", "abc": "Y"}), "Yd")


class RecognitionAccumulatorTests(unittest.TestCase):
    def test_partial_and_final_sentences(self) -> None:
        accumulator = RecognitionAccumulator()
        accumulator.consume(_event("中路", sentence_end=False))
        accumulator.consume(_event("中路集合", sentence_end=True))
        accumulator.consume(_event("打大龙", sentence_end=False))
        accumulator.consume({"header": {"event": "task-finished"}, "payload": {}})
        self.assertEqual(accumulator.final_text(), "中路集合打大龙")
        self.assertTrue(accumulator.task_finished)

    def test_heartbeat_is_ignored(self) -> None:
        accumulator = RecognitionAccumulator()
        heartbeat = _event("noise", sentence_end=False)
        heartbeat["payload"]["output"]["sentence"]["heartbeat"] = True
        accumulator.consume(heartbeat)
        self.assertEqual(accumulator.final_text(), "")

    def test_task_failed_is_an_error(self) -> None:
        accumulator = RecognitionAccumulator()
        with self.assertRaises(ASRError):
            accumulator.consume(
                {"header": {"event": "task-failed", "error_code": "X", "error_message": "failed"}}
            )


class FakeKeyboard:
    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    def press(self, key) -> None:
        self.events.append(("press", key))

    def release(self, key) -> None:
        self.events.append(("release", key))


class FakeClipboard:
    def __init__(self, initial: str = "original text") -> None:
        self.value = initial
        self.copies: list[str] = []

    def paste(self) -> str:
        return self.value

    def copy(self, value: str) -> None:
        self.value = value
        self.copies.append(value)


class InputInjectorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.keyboard = FakeKeyboard()
        self.clipboard = FakeClipboard()
        self.sleeps: list[float] = []
        self.injector = InputInjector(
            keyboard=self.keyboard,
            clipboard=self.clipboard,
            key_resolver=lambda name: name,
            sleeper=self.sleeps.append,
            uniform=lambda low, _high: low,
        )
        self.chat = {"open_chat": "shift+enter", "send_key": "enter", "prefix": "/all ", "suffix": ""}
        self.macro = {
            "key_hold_ms": [10, 20],
            "step_delay_ms": [35, 75],
            "paste_hotkey": "ctrl+v",
        }

    def test_whole_text_paste_order_and_clipboard_restore(self) -> None:
        self.injector.send_text("准备开团", self.chat, self.macro)
        self.assertEqual(self.clipboard.copies, ["/all 准备开团", "original text"])
        self.assertEqual(
            self.keyboard.events,
            [
                ("press", "shift"),
                ("press", "enter"),
                ("release", "enter"),
                ("release", "shift"),
                ("press", "ctrl"),
                ("press", "v"),
                ("release", "v"),
                ("release", "ctrl"),
                ("press", "enter"),
                ("release", "enter"),
            ],
        )
        self.assertEqual(self.sleeps.count(0.035), 3)
        self.assertTrue(all(delay in {0.010, 0.035} for delay in self.sleeps))

    def test_clipboard_is_restored_when_paste_fails(self) -> None:
        with patch.object(self.injector, "_tap_combo", side_effect=[None, RuntimeError("paste failed")]):
            with self.assertRaises(InputInjectionError):
                self.injector.send_text("撤退", self.chat, self.macro)
        self.assertEqual(self.clipboard.copies[-1], "original text")
        self.assertEqual(self.clipboard.value, "original text")

    def test_empty_text_does_nothing(self) -> None:
        self.injector.send_text("   ", self.chat, self.macro)
        self.assertEqual(self.keyboard.events, [])
        self.assertEqual(self.clipboard.copies, [])


class FakeCues:
    def __init__(self) -> None:
        self.names: list[str] = []

    def play(self, name: str) -> None:
        self.names.append(name)


class FakeWindowsButtons:
    x1 = object()
    x2 = object()


class PushToTalkStateTests(unittest.TestCase):
    def _app_at(self, pressed_at: float):
        app = entrypoint.GameVoiceTyper.__new__(entrypoint.GameVoiceTyper)
        app._session_lock = threading.Lock()
        app._stopping = threading.Event()
        app._paused = threading.Event()
        app._cues = FakeCues()
        app._session = entrypoint.VoiceSession(
            session_id=1,
            channel="team",
            pressed_at=pressed_at,
            config=load_config(PROJECT_ROOT / "config.yaml"),
        )
        return app

    def test_early_release_is_silently_discarded(self) -> None:
        app = self._app_at(time.monotonic())
        with patch.object(entrypoint.mouse, "Button", FakeWindowsButtons):
            app._on_click(0, 0, FakeWindowsButtons.x2, False)
        self.assertTrue(app._session.discard.is_set())
        self.assertTrue(app._session.released.is_set())
        self.assertFalse(app._session.recording_started.is_set())
        self.assertEqual(app._cues.names, [])

    def test_release_uses_press_time_hotkey_snapshot(self) -> None:
        app = self._app_at(time.monotonic() - 0.5)
        app._session.recording_started.set()
        app._session.recording_started_at = time.monotonic()
        # No current app config is needed for release. This models a reload that
        # swapped X1/X2 while X2 was still held.
        with patch.object(entrypoint.mouse, "Button", FakeWindowsButtons):
            app._on_click(0, 0, FakeWindowsButtons.x2, False)
        self.assertTrue(app._session.released.is_set())
        self.assertFalse(app._session.discard.is_set())

    def test_x1_is_disabled_by_default(self) -> None:
        app = self._app_at(time.monotonic())
        config = app._session.config
        with patch.object(entrypoint.mouse, "Button", FakeWindowsButtons):
            self.assertEqual(app._channel_for_button(FakeWindowsButtons.x2, config), "team")
            self.assertIsNone(app._channel_for_button(FakeWindowsButtons.x1, config))

    def test_cancelled_wait_does_not_play_start_cue(self) -> None:
        app = self._app_at(time.monotonic())
        app._session.config["hotkeys"]["hold_to_start_seconds"] = 0.0
        app._session.released.set()
        app._session.discard.set()
        self.assertFalse(app._wait_until_recording_start(app._session))
        self.assertEqual(app._cues.names, [])

    def test_elapsed_wait_starts_recording_and_cue(self) -> None:
        app = self._app_at(time.monotonic())
        app._session.config["hotkeys"]["hold_to_start_seconds"] = 0.0
        self.assertTrue(app._wait_until_recording_start(app._session))
        self.assertTrue(app._session.recording_started.is_set())
        self.assertIsNotNone(app._session.recording_started_at)
        self.assertEqual(app._cues.names, ["start"])


class FakeRecognition:
    def __init__(self) -> None:
        self.input_stopped = threading.Event()
        self.stop_called = False
        self.close_called = False

    def stop(self) -> None:
        self.stop_called = True
        self.input_stopped.set()

    def close(self) -> None:
        self.close_called = True
        self.input_stopped.set()

    def events(self):
        # A final event is not emitted until stop() signals end-of-input.
        self.input_stopped.wait(timeout=1.0)
        yield _event("收到", sentence_end=True)
        yield {"header": {"event": "task-finished"}, "payload": {}}


class ProviderLifecycleTests(unittest.TestCase):
    def test_stop_waits_for_final_event_then_closes(self) -> None:
        provider = AliyunASRProvider(
            {"final_result_timeout_seconds": 1.0}, {"sample_rate": 16000}
        )
        fake = FakeRecognition()
        provider._recognition = fake
        provider._started = True
        provider._receiver = threading.Thread(target=provider._receive_events, daemon=True)
        provider._receiver.start()
        self.assertEqual(provider.stop(), "收到")
        self.assertTrue(fake.stop_called)
        self.assertTrue(fake.close_called)
        self.assertTrue(provider._receiver_done.is_set())


def _event(text: str, sentence_end: bool) -> dict:
    return {
        "header": {"event": "result-generated"},
        "payload": {"output": {"sentence": {"text": text, "sentence_end": sentence_end}}},
    }


if __name__ == "__main__":
    unittest.main()
