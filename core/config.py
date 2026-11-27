"""YAML configuration loading and validation."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml


class ConfigError(ValueError):
    """Configuration is missing or invalid."""


def _mapping(value: Any, name: str) -> dict:
    if not isinstance(value, dict):
        raise ConfigError(f"{name} 必须是映射（mapping）")
    return value


def _number(value: Any, name: str, minimum: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{name} 必须是数字")
    if value < minimum:
        raise ConfigError(f"{name} 必须大于等于 {minimum}")
    return float(value)


def _delay_range(value: Any, name: str) -> None:
    if not isinstance(value, list) or len(value) != 2:
        raise ConfigError(f"{name} 必须是 [最小毫秒数, 最大毫秒数]")
    low = _number(value[0], f"{name}[0]")
    high = _number(value[1], f"{name}[1]")
    if low > high:
        raise ConfigError(f"{name} 的最小值不能大于最大值")


def validate_config(config: dict) -> None:
    """Fail before opening a microphone if the configuration is malformed."""
    app = _mapping(config.get("app"), "app")
    audio = _mapping(config.get("audio"), "audio")
    asr = _mapping(config.get("asr"), "asr")
    hotkeys = _mapping(config.get("hotkeys"), "hotkeys")
    macro = _mapping(config.get("macro"), "macro")
    games = _mapping(config.get("games"), "games")

    if audio.get("sample_rate") != 16000:
        raise ConfigError("audio.sample_rate 必须为 16000")
    if audio.get("channels") != 1:
        raise ConfigError("audio.channels 必须为 1")
    chunk_ms = _number(audio.get("chunk_ms"), "audio.chunk_ms", 1)
    if chunk_ms != 50:
        raise ConfigError("当前 MVP 固定使用 audio.chunk_ms: 50")
    _number(audio.get("max_recording_seconds"), "audio.max_recording_seconds", 1)

    if not str(asr.get("model", "")).strip():
        raise ConfigError("asr.model 不能为空")
    if not str(asr.get("api_key_env", "DASHSCOPE_API_KEY")).strip():
        raise ConfigError("asr.api_key_env 不能为空")
    _number(asr.get("final_result_timeout_seconds"), "asr.final_result_timeout_seconds", 0.1)
    language_hints = asr.get("language_hints", [])
    if not isinstance(language_hints, list) or not all(isinstance(item, str) for item in language_hints):
        raise ConfigError("asr.language_hints 必须是字符串数组")
    _mapping(asr.get("parameters", {}), "asr.parameters")

    team_key = str(hotkeys.get("team", "")).lower()
    all_value = hotkeys.get("all")
    all_key = str(all_value).lower() if all_value is not None else None
    if team_key not in {"x1", "x2"}:
        raise ConfigError("hotkeys.team 只能绑定 x1 或 x2")
    if all_key is not None and all_key not in {"x1", "x2"}:
        raise ConfigError("hotkeys.all 只能绑定 x1、x2，或设为 null 禁用")
    if all_key is not None and team_key == all_key:
        raise ConfigError("队内与全体频道不能绑定同一侧键")
    _number(hotkeys.get("hold_to_start_seconds", 2.0), "hotkeys.hold_to_start_seconds", 0.0)

    _delay_range(macro.get("key_hold_ms"), "macro.key_hold_ms")
    _delay_range(macro.get("step_delay_ms"), "macro.step_delay_ms")
    if not str(macro.get("paste_hotkey", "ctrl+v")).strip():
        raise ConfigError("macro.paste_hotkey 不能为空")

    fallback = str(app.get("fallback_game", "generic"))
    if fallback and fallback not in games:
        raise ConfigError(f"app.fallback_game 指向不存在的游戏: {fallback}")

    for game_name, raw_game in games.items():
        game = _mapping(raw_game, f"games.{game_name}")
        titles = game.get("window_titles", [])
        if not isinstance(titles, list) or not all(isinstance(item, str) for item in titles):
            raise ConfigError(f"games.{game_name}.window_titles 必须是字符串数组")
        channels = _mapping(game.get("channels"), f"games.{game_name}.channels")
        for channel in ("team", "all"):
            chat = _mapping(channels.get(channel), f"games.{game_name}.channels.{channel}")
            if not str(chat.get("open_chat", "")).strip():
                raise ConfigError(f"games.{game_name}.channels.{channel}.open_chat 不能为空")
            if not str(chat.get("send_key", "enter")).strip():
                raise ConfigError(f"games.{game_name}.channels.{channel}.send_key 不能为空")

    replacements = config.get("replacements", {})
    _mapping(replacements, "replacements")
    if not all(isinstance(key, str) and isinstance(value, str) for key, value in replacements.items()):
        raise ConfigError("replacements 的键和值都必须是字符串")


def load_config(path: str | os.PathLike[str]) -> dict:
    config_path = Path(path).expanduser().resolve()
    try:
        with config_path.open("r", encoding="utf-8") as handle:
            config = yaml.safe_load(handle)
    except FileNotFoundError as exc:
        raise ConfigError(f"找不到配置文件: {config_path}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"YAML 解析失败: {exc}") from exc

    config = _mapping(config, "配置根节点")
    validate_config(config)
    return config
