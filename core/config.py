"""YAML configuration loading, validation, and GUI-friendly persistence."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

import yaml

SECRETS_FILENAME = "secrets.yaml"
# Windows side buttons plus the wheel click, all addressable as pynput Button names.
SUPPORTED_BUTTONS = ("x1", "x2", "middle")

_HEADER = """\
# GameVoiceTyper 配置文件
# 大多数选项可以直接在图形界面里修改，保存时本文件会被重新生成。
# 百炼 API Key 不写在这里，而是保存在同目录的 secrets.yaml（已被 .gitignore 忽略）。
"""

_SECTION_COMMENTS = {
    "app": "# 未匹配到游戏窗口时是否允许上屏；true 表示只允许白名单游戏。",
    "audio": "# 音频格式为百炼实时识别要求：16kHz / 16bit / 单声道 / 50ms 分片。",
    "asr": "# 语音识别：model 可选 fun-asr-realtime 或 paraformer-realtime-v2。",
    "hotkeys": "# 触发方式：按住 side 键满 hold_to_start_seconds 秒开始录音，松开结束。",
    "macro": "# 上屏宏：键程与步骤间隔使用随机毫秒抖动，避免固定节奏。",
    "games": "# 各游戏聊天框按键映射；window_titles 为只读窗口标题匹配。",
    "replacements": "# 本地字面量替换（长词优先，非正则），用于纠正游戏黑话。",
}

_SECTION_ORDER = ("app", "audio", "asr", "hotkeys", "macro", "games", "replacements")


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
    if team_key not in SUPPORTED_BUTTONS:
        raise ConfigError("hotkeys.team 只能绑定 x1、x2 或 middle")
    if all_key is not None and all_key not in SUPPORTED_BUTTONS:
        raise ConfigError("hotkeys.all 只能绑定 x1、x2、middle，或设为 null 禁用")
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
    _apply_secrets(config, config_path)
    return config


def render_config_yaml(config: dict) -> str:
    """Serialize with stable ordering and short section comments."""
    blocks = [_HEADER.rstrip()]
    for key in _SECTION_ORDER:
        if key not in config:
            continue
        body = yaml.safe_dump(
            {key: config[key]},
            allow_unicode=True,
            sort_keys=False,
            default_flow_style=False,
            width=1000,
        ).rstrip()
        comment = _SECTION_COMMENTS.get(key)
        blocks.append(f"{comment}\n{body}" if comment else body)
    return "\n\n".join(blocks) + "\n"


def save_config(config: dict, path: str | os.PathLike[str]) -> Path:
    """Validate, back up the old file, then replace it atomically."""
    config_path = Path(path).expanduser().resolve()
    validate_config(config)
    text = render_config_yaml(config)
    if config_path.exists():
        try:
            shutil.copy2(config_path, config_path.with_suffix(config_path.suffix + ".bak"))
        except OSError:
            pass
    temporary = config_path.with_suffix(config_path.suffix + ".tmp")
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, config_path)
    return config_path


def secrets_path_for(config_path: str | os.PathLike[str]) -> Path:
    return Path(config_path).expanduser().resolve().with_name(SECRETS_FILENAME)


def load_api_key(config_path: str | os.PathLike[str]) -> str:
    path = secrets_path_for(config_path)
    if not path.exists():
        return ""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return ""
    if not isinstance(data, dict):
        return ""
    value = data.get("api_key")
    if not value and isinstance(data.get("asr"), dict):
        value = data["asr"].get("api_key")
    return str(value or "").strip()


def save_api_key(config_path: str | os.PathLike[str], api_key: str) -> Path:
    """Keep the key out of config.yaml so it can never be committed by accident."""
    path = secrets_path_for(config_path)
    key = api_key.strip()
    if not key:
        if path.exists():
            path.unlink()
        return path
    escaped = key.replace("\\", "\\\\").replace('"', '\\"')
    path.write_text(
        "# 百炼 API Key 本地保存，请勿提交到 Git（已在 .gitignore 中忽略）。\n"
        f'api_key: "{escaped}"\n',
        encoding="utf-8",
    )
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def _apply_secrets(config: dict, config_path: Path) -> None:
    """secrets.yaml fills api_key when it is not set inline or via environment."""
    asr = config.get("asr", {})
    if str(asr.get("api_key", "") or "").strip():
        return
    key = load_api_key(config_path)
    if key:
        asr["api_key"] = key
