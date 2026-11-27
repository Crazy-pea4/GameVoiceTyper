# GameVoiceTyper

面向 Windows 10/11 玩家的开源轻量级语音转游戏聊天工具。按住鼠标侧键说话，松开后通过阿里云百炼实时语音识别，将整段文字粘贴到游戏聊天框并发送。本地不加载语音模型，不占用 GPU 推理算力。

> 仅支持 Windows。云端识别仍会产生少量 CPU、网络与音频采集开销，并按阿里云实际用量计费。松键后的延迟取决于网络、模型和负载，不能承诺固定为 100–200ms。

## 功能

- 默认仅启用 X2（鼠标前侧/前进键）；X1 默认不触发。
- 按住 X2 满 **2 秒**才开始录音，松开立即结束；提前松开会静默取消。
- 开始录音时播放两声上行的“噔叮～”提示音。
- 16kHz、16bit、单声道 PCM，50ms 分片，边采集边推流。
- 建连期间先缓冲音频，连接成功后立即补发，减少句首漏字。
- 最长录音 30 秒，从真正开始录音时计时。
- 使用整段 `Ctrl+V` 上屏，不逐字模拟中文输入。
- 上屏前备份原剪贴板文本，完成后在 `finally` 中恢复。
- 键程 10–20ms、步骤间隔 35–75ms，全部使用 `random.uniform` 抖动。
- 系统托盘支持暂停/恢复、重载配置、退出。
- 无 Overlay，仅异步蜂鸣提示音。

## 默认游戏映射

| 游戏 | 窗口标题包含 | 队内 | 全体 |
|---|---|---|---|
| 英雄联盟 | `League of Legends` / `英雄联盟` | `Enter` | `Shift+Enter` |
| CS2 | `Counter-Strike 2` / `CS2` | `U` | `Y` |
| Dota 2 | `Dota 2` | `Enter` | `Shift+Enter` |
| 守望先锋（实验） | `Overwatch` / `守望先锋` | `Enter` | `Enter`（同一路径） |
| generic | 未匹配窗口的回退 | `Enter` | `Enter` |

《守望先锋》当前只提供单一路径实验适配：只执行 `Enter → Ctrl+V → Enter`，不选择或切换聊天频道，也不添加任何命令前缀。默认仅 X2 触发；手动启用 X1 后两个侧键同效。发送目标完全取决于游戏当前聊天频道，请先在训练靶场或自定义房间测试。

表中“全体”映射需将 `hotkeys.all` 从 `null` 改为 `x1` 后才会启用；默认只有 X2 的队内/主路径触发。

请以游戏内实际聊天键位为准修改 `config.yaml`。对于 `/all` 命令式游戏，可设置 `prefix: "/all "`，程序会把前缀与识别文本一起写入剪贴板，而不是逐字输入。

默认 `restrict_to_known_games: false`，因此未识别窗口会使用 generic 映射。若希望只在前三个白名单游戏中上屏，请改为 `true`。窗口标题因版本或语言不同而无法匹配时，只需在对应 `window_titles` 中增加实际标题。

## 快速开始

### 1. 准备 Python 与依赖

推荐 64 位 Python 3.10–3.13，以管理员身份打开 PowerShell：

```powershell
cd game-voice-typer
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

`DashScope` 依赖限定为 2.x，代码使用 `client.audio.asr.recognize`，不要混用 1.x 的旧 `RecognitionCallback` 示例。

### 2. 配置百炼 API Key

先开通阿里云百炼并获取 API Key。推荐仅在当前 PowerShell 会话设置环境变量：

```powershell
$env:DASHSCOPE_API_KEY = "sk-你的密钥"
python main.py
```

也可把密钥填入 `config.yaml` 的 `asr.api_key`，但不建议这样做，尤其不要提交到 Git。`workspace` 留空时使用默认端点；如使用业务空间专属域名，请填写真实 Workspace ID，并确保 `region` 与 API Key 地域一致。

默认模型为 `fun-asr-realtime`，可切换为 `paraformer-realtime-v2`。`vocabulary_id` 应填写百炼预编译热词表 ID，不是任意本地名称。附加模型参数放入 `asr.parameters`；切换模型后请检查参数是否被该模型支持。

### 3. 使用

1. 保持工具运行，托盘出现麦克风图标。
2. 切到游戏，持续按住鼠标前侧键 X2，等待期间不会录音。
3. 按住满 2 秒，听到“噔叮～”后开始说话，并继续按住侧键。
4. 松开 X2 立即结束录音，等待识别和自动发送。
5. 一次只处理一段语音；上一段仍在识别或上屏时，新按下事件会被忽略。

提示音：开始录音为两声上行“噔叮～”，成功为两声较高上行音，失败为一声低音。未满 2 秒就松开时静默取消，不播放开始音。日志不会默认打印完整识别文本。X1 默认禁用，可在 `hotkeys.all` 设置为 `x1` 后启用。

托盘菜单：

- **暂停监听**：取消当前未上屏会话并忽略侧键。
- **恢复监听**：重新启用侧键。
- **重载 config.yaml**：校验新配置；失败时保留旧配置。已进行中的会话仍使用其按下时的快照。
- **退出**：停止监听、标记当前会话丢弃并关闭资源。

## 管理员权限

Windows 的 UIPI/完整性级别可能阻止普通权限进程向管理员权限游戏发送模拟键盘输入。**如果游戏以管理员身份运行，本工具也必须以管理员身份启动。** 最简单的方式是以管理员身份打开 PowerShell，再启动 Python 或 exe。本工具不会自动提权。

同时检查 Windows 的麦克风隐私权限：设置 → 隐私和安全性 → 麦克风，允许桌面应用访问麦克风。

## 反作弊安全边界

本项目只实现普通桌面自动化，不保证任何游戏或反作弊系统一定接受模拟输入，也不承诺“零封号”。使用者应自行遵守游戏规则与服务条款。

代码必须始终保持以下边界：

1. **零进程接触**：不调用 `OpenProcess` 读取游戏内存，不做 DLL 注入，不加载驱动；游戏识别仅使用 `GetForegroundWindow` 和 `GetWindowTextW` 读取前台标题。
2. **非拦截式监听**：`pynput.mouse.Listener(..., suppress=False)`，不吞掉、不阻塞原生侧键事件。
3. **无全屏透明 Overlay**：不绘制透视或悬浮层，状态只用异步提示音。
4. **拟人化延迟**：所有宏键程和步骤间隔都带随机抖动，不固定毫秒连发。
5. **不绕过内核屏蔽**：对 Riot Vanguard 等在内核层过滤 `LLMHF_INJECTED` 输入的游戏不做驱动或其他绕过。

**《无畏契约》/ Riot Vanguard 不在支持列表中。** EAC、BattlEye、VAC、ACE 等环境也应先确认游戏规则；遇到模拟输入被丢弃就停止在该游戏使用，不尝试规避。

## 配置与故障排查

- `audio.device: null` 使用系统默认输入设备；也可填写 `sounddevice` 的设备序号。
- `replacements` 是本地字面量替换词典，长键优先，不执行正则。
- 如果按键无反应，确认鼠标确实产生 X2、工具未暂停，并查看控制台日志；使用 X1 时需先在配置中启用。
- 如果能识别但游戏无文字，优先检查管理员权限、前台标题和聊天键映射。
- 如果浏览器或聊天软件误触发 generic，请把 `restrict_to_known_games` 改为 `true`。
- 剪贴板保护基于 `pyperclip`，只保证文本内容；不要在上屏期间手动操作剪贴板，图片等非文本格式不在 MVP 的备份范围内。
- 音频会发送至阿里云；请根据隐私要求与网络条件决定是否使用。

## 打包为单文件 exe

在项目目录安装 PyInstaller，然后在 Windows CMD 或 PowerShell 执行同一行命令：

```powershell
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --console --name GameVoiceTyper --collect-all dashscope --collect-all sounddevice --hidden-import pystray._win32 main.py
copy config.yaml dist\config.yaml
```

调试稳定后可把 `--console` 改为 `--windowed`；无控制台版本发生错误时没有日志窗口，建议先保留 `--console`。将 `dist\GameVoiceTyper.exe` 与同目录的 `config.yaml` 一起分发，并在运行环境设置 `DASHSCOPE_API_KEY`。若游戏为管理员权限，exe 同样需要右键“以管理员身份运行”。

## 开发测试

```powershell
python -m unittest discover -s tests -v
python -m compileall main.py core providers tests
```

测试不需要真实麦克风、游戏窗口或云端 API Key，覆盖配置加载、窗口匹配、替换词典、识别结果聚合、粘贴顺序和剪贴板恢复。真实 Windows 游戏兼容性与云端延迟仍必须在目标机器验证。

## 工程结构

```text
game-voice-typer/
├── main.py
├── config.yaml
├── requirements.txt
├── core/
│   ├── audio_cue.py
│   ├── config.py
│   ├── input_injector.py
│   ├── text_processor.py
│   └── window_detector.py
├── providers/
│   ├── base.py
│   └── aliyun_asr.py
└── tests/
    └── test_core.py
```

官方接口参考：

- https://www.alibabacloud.com/help/zh/model-studio/fun-asr-realtime-websocket-sdk-python
- https://www.alibabacloud.com/help/en/model-studio/realtime-websocket-python-sdk-paraformer

---

# GameVoiceTyper (English)

GameVoiceTyper is a lightweight, open-source push-to-talk utility for Windows 10/11. Hold a mouse side button, speak, and release. It streams audio to Aliyun Bailian, pastes the final text into the game chat box, and sends it. No local speech model or GPU inference is used.

Cloud recognition still consumes network/API quota and some local audio/CPU resources. Final-result latency depends on the service and network; a fixed 100–200ms latency is not guaranteed.

## Controls and defaults

- **X2 / mouse Forward:** the only enabled trigger by default. Hold it for **2 seconds** before recording starts, then keep holding while speaking.
- **X1 / mouse Back:** disabled by default (`hotkeys.all: null`). Set it to `x1` to enable the secondary/all-chat action.
- Releasing before two seconds silently cancels without opening the microphone or cloud session. Releasing after the start cue ends recording. Maximum recording length is 30 seconds from the actual recording start.
- The recording-start cue is a two-note rising “deng-ding” sound.
- League of Legends: `Enter` team, `Shift+Enter` all.
- CS2: `U` team, `Y` all.
- Dota 2: `Enter` team, `Shift+Enter` all.
- Overwatch (experimental): only `Enter → Ctrl+V → Enter`; no channel selection, channel switching, or command prefix. X2 is enabled by default; X1 behaves the same if enabled.
- Generic fallback: `Enter` for both channels. Use `prefix: "/all "` for command-style all chat.
- Only one utterance is processed at a time.

For Overwatch, the destination is whatever chat channel the game currently has selected. Test first in the Practice Range or a custom match.

Edit `config.yaml` to match your actual in-game bindings and foreground window title. By default, unknown windows use the generic mapping. Set `app.restrict_to_known_games: true` to suppress injection outside explicitly matched games.

## Setup

Run in PowerShell, preferably elevated if your game runs elevated:

```powershell
cd game-voice-typer
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:DASHSCOPE_API_KEY = "sk-your-key"
python main.py
```

The project requires DashScope 2.x and uses `client.audio.asr.recognize`. The default model is `fun-asr-realtime`; `paraformer-realtime-v2` is also supported. You may optionally set `workspace`, `vocabulary_id`, `language_hints`, and model-specific `parameters` in `config.yaml`. Prefer the `DASHSCOPE_API_KEY` environment variable over storing a secret in YAML.

The tray icon provides **Pause/Resume**, **Reload config.yaml**, and **Exit**. Pausing cancels the active unsent session. Reload is validated and applies to subsequent button presses; an invalid reload leaves the previous configuration active.

## Permission, clipboard, and privacy notes

If the game runs as administrator, start this tool as administrator too; Windows may otherwise block synthetic keyboard input across integrity levels. The program never elevates itself. Enable microphone access for desktop apps in Windows Privacy settings.

Text is pasted as a whole with `Ctrl+V`, never typed character by character. The original clipboard text is restored in a `finally` block. This MVP only preserves clipboard text, not images or arbitrary clipboard formats. Avoid using the clipboard during injection. Audio is sent to Aliyun and API charges may apply.

## Anti-cheat boundaries

- No process memory access, DLL injection, custom drivers, or process handles.
- Foreground game detection uses only `GetForegroundWindow` and `GetWindowTextW`.
- Mouse hooks use `suppress=False`; native side-button events are never consumed.
- No transparent overlay; status feedback uses asynchronous beeps.
- Key holds (10–20ms) and macro steps (35–75ms) use randomized timing.
- No bypass for Vanguard or any kernel-level synthetic-input filtering.

**VALORANT / Riot Vanguard is unsupported.** No compatibility or ban-safety guarantee is made for EAC, BattlEye, VAC, ACE, or any other title. Follow the game's rules, and do not use this tool where simulated input is prohibited or discarded.

## Build a single executable

```powershell
python -m pip install pyinstaller
python -m PyInstaller --noconfirm --clean --onefile --console --name GameVoiceTyper --collect-all dashscope --collect-all sounddevice --hidden-import pystray._win32 main.py
copy config.yaml dist\config.yaml
```

Keep `--console` while troubleshooting. Replace it with `--windowed` for a console-free build. Distribute `dist\GameVoiceTyper.exe` together with `dist\config.yaml`, set `DASHSCOPE_API_KEY` in the runtime environment, and run the exe as administrator when the game does.

## Tests

```powershell
python -m unittest discover -s tests -v
python -m compileall main.py core providers tests
```

Unit tests use fakes and need neither a microphone nor an API key. Real Windows input delivery, game-specific anti-cheat behavior, microphone selection, and cloud latency must still be tested on the target PC.
