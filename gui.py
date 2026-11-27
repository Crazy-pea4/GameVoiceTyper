"""Tkinter settings window: configure the tool without touching PowerShell."""

from __future__ import annotations

import copy
import logging
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from core.config import (
    ConfigError,
    SUPPORTED_BUTTONS,
    load_api_key,
    load_config,
    save_api_key,
    save_config,
    validate_config,
)
from core.logging_setup import log_directory
from core.tray import create_tray, open_in_editor

logger = logging.getLogger(__name__)

# Logging handler sink shared with main.py before the window exists.
LOG_QUEUE: queue.Queue[str] = queue.Queue()

BUTTON_LABELS = {
    "x2": "鼠标前进键 (X2)",
    "x1": "鼠标后退键 (X1)",
    "middle": "鼠标中键",
}
LABEL_TO_BUTTON = {label: name for name, label in BUTTON_LABELS.items()}
MODELS = ("fun-asr-realtime", "paraformer-realtime-v2")
MAX_LOG_LINES = 1500


def resource_path(relative: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / relative


class SettingsWindow:
    def __init__(self, app, config_path: Path) -> None:
        self.app = app
        self.config_path = Path(config_path)
        self.config = load_config(self.config_path)
        self._commands: queue.Queue[str] = queue.Queue()
        self._quitting = False
        self._hidden_hint_shown = False
        self._tray = None

        self.root = tk.Tk()
        self.root.title("GameVoiceTyper 设置")
        self.root.geometry("660x660")
        self.root.minsize(620, 600)
        self._apply_theme()
        self._build()
        self._load_into_widgets()

        self.app.set_status_listener(self._status_from_worker)
        self.root.protocol("WM_DELETE_WINDOW", self.hide)
        self.root.after(120, self._poll)

    # ------------------------------------------------------------------ look
    def _apply_theme(self) -> None:
        family = "Microsoft YaHei UI" if sys.platform == "win32" else "PingFang SC"
        try:
            self.root.option_add("*Font", (family, 9))
            self.root.option_add("*TCombobox*Listbox.font", (family, 9))
        except tk.TclError:
            pass
        style = ttk.Style(self.root)
        for name in ("vista", "winnative", "clam"):
            if name in style.theme_names():
                style.theme_use(name)
                break
        style.configure("Hint.TLabel", foreground="#6b7280")
        style.configure("Status.TLabel", font=(family, 9, "bold"))
        icon = resource_path("assets/app.ico")
        if icon.exists():
            try:
                self.root.iconbitmap(str(icon))
            except tk.TclError:
                pass

    # ------------------------------------------------------------------ build
    def _build(self) -> None:
        outer = ttk.Frame(self.root, padding=(14, 12))
        outer.pack(fill="both", expand=True)

        header = ttk.Frame(outer)
        header.pack(fill="x")
        ttk.Label(header, text="GameVoiceTyper", font=("Segoe UI", 15, "bold")).pack(side="left")
        ttk.Label(
            header,
            text="按住鼠标侧键说话，松开自动发送到游戏聊天框",
            style="Hint.TLabel",
        ).pack(side="left", padx=(10, 0), pady=(4, 0))

        notebook = ttk.Notebook(outer)
        notebook.pack(fill="both", expand=True, pady=(10, 8))
        self._build_voice_tab(notebook)
        self._build_trigger_tab(notebook)
        self._build_inject_tab(notebook)
        self._build_log_tab(notebook)

        status_bar = ttk.Frame(outer)
        status_bar.pack(fill="x", pady=(0, 6))
        self.status_dot = ttk.Label(status_bar, text="●", style="Status.TLabel", foreground="#16a34a")
        self.status_dot.pack(side="left")
        self.state_var = tk.StringVar(value="监听中")
        ttk.Label(status_bar, textvariable=self.state_var, style="Status.TLabel").pack(side="left", padx=(4, 12))
        self.activity_var = tk.StringVar(value="等待触发")
        ttk.Label(status_bar, textvariable=self.activity_var, style="Hint.TLabel").pack(side="left")

        buttons = ttk.Frame(outer)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="保存并应用", command=self.save).pack(side="left")
        ttk.Button(buttons, text="放弃修改", command=self.reload).pack(side="left", padx=6)
        ttk.Button(buttons, text="打开 config.yaml", command=self.open_config).pack(side="left")
        ttk.Label(buttons, text="关闭窗口会最小化到托盘", style="Hint.TLabel").pack(side="right")

    def _build_voice_tab(self, notebook: ttk.Notebook) -> None:
        tab = ttk.Frame(notebook, padding=14)
        notebook.add(tab, text="语音识别")
        tab.columnconfigure(1, weight=1)

        ttk.Label(tab, text="百炼 API Key").grid(row=0, column=0, sticky="w", pady=6)
        key_row = ttk.Frame(tab)
        key_row.grid(row=0, column=1, sticky="ew", pady=6)
        key_row.columnconfigure(0, weight=1)
        self.api_key_var = tk.StringVar()
        self.key_entry = ttk.Entry(key_row, textvariable=self.api_key_var, show="•")
        self.key_entry.grid(row=0, column=0, sticky="ew")
        self.show_key_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            key_row, text="显示", variable=self.show_key_var, command=self._toggle_key_visibility
        ).grid(row=0, column=1, padx=(8, 0))

        ttk.Label(tab, text="识别模型").grid(row=1, column=0, sticky="w", pady=6)
        self.model_var = tk.StringVar()
        ttk.Combobox(
            tab, textvariable=self.model_var, values=list(MODELS), state="readonly"
        ).grid(row=1, column=1, sticky="ew", pady=6)

        ttk.Label(tab, text="服务地域").grid(row=2, column=0, sticky="w", pady=6)
        self.region_var = tk.StringVar()
        ttk.Entry(tab, textvariable=self.region_var).grid(row=2, column=1, sticky="ew", pady=6)

        ttk.Label(tab, text="热词表 ID").grid(row=3, column=0, sticky="w", pady=6)
        self.vocabulary_var = tk.StringVar()
        ttk.Entry(tab, textvariable=self.vocabulary_var).grid(row=3, column=1, sticky="ew", pady=6)

        ttk.Label(tab, text="识别语种").grid(row=4, column=0, sticky="w", pady=6)
        self.language_var = tk.StringVar()
        ttk.Entry(tab, textvariable=self.language_var).grid(row=4, column=1, sticky="ew", pady=6)

        hint = (
            "在阿里云百炼控制台创建 API Key 后粘贴到上方即可。密钥单独保存在同目录的 "
            "secrets.yaml，不会写进 config.yaml，也不会被 Git 提交。\n"
            "热词表 ID 用于提升英雄名、地图名等专有名词的识别率，可留空。\n"
            "识别语种用逗号分隔，例如 zh 或 zh,en；fun-asr-realtime 建议只填 zh。"
        )
        ttk.Label(tab, text=hint, style="Hint.TLabel", wraplength=560, justify="left").grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(14, 0)
        )

    def _build_trigger_tab(self, notebook: ttk.Notebook) -> None:
        tab = ttk.Frame(notebook, padding=14)
        notebook.add(tab, text="触发方式")
        tab.columnconfigure(1, weight=1)

        ttk.Label(tab, text="触发按键").grid(row=0, column=0, sticky="w", pady=6)
        self.team_button_var = tk.StringVar()
        ttk.Combobox(
            tab,
            textvariable=self.team_button_var,
            values=list(LABEL_TO_BUTTON),
            state="readonly",
        ).grid(row=0, column=1, sticky="ew", pady=6)

        ttk.Label(tab, text="全体频道按键").grid(row=1, column=0, sticky="w", pady=6)
        self.all_button_var = tk.StringVar()
        ttk.Combobox(
            tab,
            textvariable=self.all_button_var,
            values=["禁用"] + list(LABEL_TO_BUTTON),
            state="readonly",
        ).grid(row=1, column=1, sticky="ew", pady=6)

        ttk.Label(tab, text="按住时长").grid(row=2, column=0, sticky="w", pady=6)
        hold_row = ttk.Frame(tab)
        hold_row.grid(row=2, column=1, sticky="w", pady=6)
        self.hold_var = tk.StringVar()
        ttk.Spinbox(
            hold_row, textvariable=self.hold_var, from_=0.0, to=10.0, increment=0.1, width=8
        ).pack(side="left")
        ttk.Label(hold_row, text="秒后开始录音（不足则整段丢弃）").pack(side="left", padx=(8, 0))

        ttk.Label(tab, text="最长录音").grid(row=3, column=0, sticky="w", pady=6)
        max_row = ttk.Frame(tab)
        max_row.grid(row=3, column=1, sticky="w", pady=6)
        self.max_record_var = tk.StringVar()
        ttk.Spinbox(
            max_row, textvariable=self.max_record_var, from_=5, to=180, increment=5, width=8
        ).pack(side="left")
        ttk.Label(max_row, text="秒后自动结束").pack(side="left", padx=(8, 0))

        ttk.Button(tab, text="试听开始提示音", command=self.test_cue).grid(
            row=4, column=1, sticky="w", pady=(10, 0)
        )

        hint = (
            "松开按键后，识别文本会按下面顺序发送：呼出聊天框 → Ctrl+V → Enter。\n"
            "按住不足设定时长就松开会静默取消，既不占用麦克风也不会调用云端识别。"
        )
        ttk.Label(tab, text=hint, style="Hint.TLabel", wraplength=560, justify="left").grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(16, 0)
        )

    def _build_inject_tab(self, notebook: ttk.Notebook) -> None:
        tab = ttk.Frame(notebook, padding=14)
        notebook.add(tab, text="游戏与上屏")
        tab.columnconfigure(1, weight=1)

        self.restrict_var = tk.BooleanVar()
        ttk.Checkbutton(
            tab,
            text="仅在已识别的游戏窗口中上屏（避免在浏览器、聊天软件里误触发）",
            variable=self.restrict_var,
        ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))

        ttk.Label(tab, text="粘贴快捷键").grid(row=1, column=0, sticky="w", pady=5)
        self.paste_var = tk.StringVar()
        ttk.Entry(tab, textvariable=self.paste_var, width=16).grid(row=1, column=1, sticky="w", pady=5)

        ttk.Label(tab, text="按键时长抖动").grid(row=2, column=0, sticky="w", pady=5)
        hold_range = ttk.Frame(tab)
        hold_range.grid(row=2, column=1, sticky="w", pady=5)
        self.key_hold_min_var = tk.StringVar()
        self.key_hold_max_var = tk.StringVar()
        ttk.Spinbox(hold_range, textvariable=self.key_hold_min_var, from_=5, to=60, width=6).pack(side="left")
        ttk.Label(hold_range, text="~").pack(side="left", padx=4)
        ttk.Spinbox(hold_range, textvariable=self.key_hold_max_var, from_=5, to=60, width=6).pack(side="left")
        ttk.Label(hold_range, text="毫秒").pack(side="left", padx=(4, 0))

        ttk.Label(tab, text="步骤间隔抖动").grid(row=3, column=0, sticky="w", pady=5)
        step_range = ttk.Frame(tab)
        step_range.grid(row=3, column=1, sticky="w", pady=5)
        self.step_min_var = tk.StringVar()
        self.step_max_var = tk.StringVar()
        ttk.Spinbox(step_range, textvariable=self.step_min_var, from_=10, to=300, width=6).pack(side="left")
        ttk.Label(step_range, text="~").pack(side="left", padx=4)
        ttk.Spinbox(step_range, textvariable=self.step_max_var, from_=10, to=300, width=6).pack(side="left")
        ttk.Label(step_range, text="毫秒").pack(side="left", padx=(4, 0))

        ttk.Label(tab, text="已配置的游戏").grid(row=4, column=0, sticky="nw", pady=(12, 5))
        table_frame = ttk.Frame(tab)
        table_frame.grid(row=4, column=1, sticky="nsew", pady=(12, 5))
        tab.rowconfigure(4, weight=1)
        table_frame.columnconfigure(0, weight=1)
        self.games_table = ttk.Treeview(
            table_frame,
            columns=("titles", "team", "all"),
            show="tree headings",
            height=7,
        )
        self.games_table.heading("#0", text="游戏")
        self.games_table.heading("titles", text="窗口标题")
        self.games_table.heading("team", text="队内键")
        self.games_table.heading("all", text="全体键")
        self.games_table.column("#0", width=110, anchor="w")
        self.games_table.column("titles", width=200, anchor="w")
        self.games_table.column("team", width=70, anchor="center")
        self.games_table.column("all", width=70, anchor="center")
        self.games_table.grid(row=0, column=0, sticky="nsew")

        ttk.Label(
            tab,
            text="游戏映射与文字替换请直接编辑 config.yaml；修改后点“保存并应用”旁边的重载即可生效。",
            style="Hint.TLabel",
            wraplength=560,
            justify="left",
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(6, 0))

    def _build_log_tab(self, notebook: ttk.Notebook) -> None:
        tab = ttk.Frame(notebook, padding=(10, 10))
        notebook.add(tab, text="运行日志")
        tab.columnconfigure(0, weight=1)
        tab.rowconfigure(0, weight=1)

        self.log_text = tk.Text(tab, height=18, wrap="none", state="disabled", relief="flat")
        scroll = ttk.Scrollbar(tab, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")

        row = ttk.Frame(tab)
        row.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        ttk.Button(row, text="清空", command=self._clear_log).pack(side="left")
        ttk.Button(row, text="打开日志文件夹", command=self._open_log_folder).pack(side="left", padx=6)

    # -------------------------------------------------------------- data flow
    def _load_into_widgets(self) -> None:
        config = self.config
        asr = config["asr"]
        self.api_key_var.set(load_api_key(self.config_path) or str(asr.get("api_key", "") or ""))
        self.model_var.set(str(asr.get("model", MODELS[0])))
        self.region_var.set(str(asr.get("region", "cn-beijing")))
        self.vocabulary_var.set(str(asr.get("vocabulary_id", "") or ""))
        self.language_var.set(", ".join(asr.get("language_hints") or ["zh"]))

        hotkeys = config["hotkeys"]
        self.team_button_var.set(BUTTON_LABELS.get(str(hotkeys.get("team", "x2")).lower(), BUTTON_LABELS["x2"]))
        all_value = hotkeys.get("all")
        self.all_button_var.set(
            BUTTON_LABELS.get(str(all_value).lower(), "禁用") if all_value else "禁用"
        )
        self.hold_var.set(f"{float(hotkeys.get('hold_to_start_seconds', 2.0)):.1f}")
        self.max_record_var.set(str(config["audio"]["max_recording_seconds"]))

        macro = config["macro"]
        self.restrict_var.set(bool(config["app"].get("restrict_to_known_games", False)))
        self.paste_var.set(str(macro.get("paste_hotkey", "ctrl+v")))
        key_hold = macro.get("key_hold_ms") or [10, 20]
        step_delay = macro.get("step_delay_ms") or [35, 75]
        self.key_hold_min_var.set(str(key_hold[0]))
        self.key_hold_max_var.set(str(key_hold[1]))
        self.step_min_var.set(str(step_delay[0]))
        self.step_max_var.set(str(step_delay[1]))

        self._fill_games_table()

    def _fill_games_table(self) -> None:
        for item in self.games_table.get_children():
            self.games_table.delete(item)
        for name, game in self.config.get("games", {}).items():
            channels = game.get("channels", {})
            titles = game.get("window_titles") or []
            self.games_table.insert(
                "",
                "end",
                text=name,
                values=(
                    " / ".join(titles) if titles else "（通用回退）",
                    channels.get("team", {}).get("open_chat", "-"),
                    channels.get("all", {}).get("open_chat", "-"),
                ),
            )

    @staticmethod
    def _read_number(variable: tk.StringVar, label: str, minimum: float) -> float:
        try:
            value = float(str(variable.get()).replace(",", ".").strip())
        except (TypeError, ValueError):
            raise ConfigError(f"{label} 必须填写数字") from None
        if value < minimum:
            raise ConfigError(f"{label} 不能小于 {minimum}")
        return value

    def _collect(self) -> tuple[dict, str]:
        config = copy.deepcopy(self.config)
        team = LABEL_TO_BUTTON.get(self.team_button_var.get())
        if team not in SUPPORTED_BUTTONS:
            raise ConfigError("请选择触发按键")
        all_label = self.all_button_var.get()
        all_button = None if all_label == "禁用" else LABEL_TO_BUTTON.get(all_label)
        if all_button is not None and all_button == team:
            raise ConfigError("触发按键与全体频道按键不能相同")

        hold = self._read_number(self.hold_var, "按住时长", 0.0)
        max_record = self._read_number(self.max_record_var, "最长录音", 5)

        key_hold_min = self._read_number(self.key_hold_min_var, "按键时长抖动下限", 1)
        key_hold_max = self._read_number(self.key_hold_max_var, "按键时长抖动上限", 1)
        step_min = self._read_number(self.step_min_var, "步骤间隔下限", 1)
        step_max = self._read_number(self.step_max_var, "步骤间隔上限", 1)
        if key_hold_min > key_hold_max:
            raise ConfigError("按键时长抖动：下限不能大于上限")
        if step_min > step_max:
            raise ConfigError("步骤间隔抖动：下限不能大于上限")

        paste = self.paste_var.get().strip()
        if not paste:
            raise ConfigError("粘贴快捷键不能为空")

        language_hints = [
            part.strip() for part in self.language_var.get().replace("，", ",").split(",") if part.strip()
        ] or ["zh"]

        config["hotkeys"]["team"] = team
        config["hotkeys"]["all"] = all_button
        config["hotkeys"]["hold_to_start_seconds"] = round(hold, 2)
        config["audio"]["max_recording_seconds"] = int(round(max_record))
        config["asr"]["model"] = self.model_var.get()
        config["asr"]["region"] = self.region_var.get().strip() or "cn-beijing"
        config["asr"]["vocabulary_id"] = self.vocabulary_var.get().strip()
        config["asr"]["language_hints"] = language_hints
        config["app"]["restrict_to_known_games"] = bool(self.restrict_var.get())
        config["macro"]["paste_hotkey"] = paste
        config["macro"]["key_hold_ms"] = [int(round(key_hold_min)), int(round(key_hold_max))]
        config["macro"]["step_delay_ms"] = [int(round(step_min)), int(round(step_max))]
        return config, self.api_key_var.get().strip()

    def save(self) -> None:
        try:
            config, api_key = self._collect()
            validate_config(config)
        except ConfigError as exc:
            messagebox.showerror("配置有误", str(exc), parent=self.root)
            return
        if not api_key and not messagebox.askyesno(
            "还没有填写 API Key",
            "没有 API Key 时无法进行语音识别，仍要保存吗？",
            parent=self.root,
        ):
            return
        try:
            save_config(config, self.config_path)
            save_api_key(self.config_path, api_key)
        except (ConfigError, OSError) as exc:
            messagebox.showerror("保存失败", str(exc), parent=self.root)
            return

        self.config = config
        self._fill_games_table()
        if self.app.reload_config():
            self.activity_var.set("设置已保存并生效")
        else:
            self.activity_var.set("已保存，但应用失败，请查看日志")

    def reload(self) -> None:
        try:
            self.config = load_config(self.config_path)
        except ConfigError as exc:
            messagebox.showerror("配置文件有误", str(exc), parent=self.root)
            return
        self._load_into_widgets()
        self.activity_var.set("已重新载入配置")

    def open_config(self) -> None:
        open_in_editor(self.config_path)

    def test_cue(self) -> None:
        self.app.play_cue("start")
        self.activity_var.set("已播放开始提示音")

    def _toggle_key_visibility(self) -> None:
        self.key_entry.configure(show="" if self.show_key_var.get() else "•")

    def _clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _open_log_folder(self) -> None:
        open_in_editor(log_directory(self.config_path.parent))

    # ------------------------------------------------------------- status I/O
    def _status_from_worker(self, text: str) -> None:
        self._commands.put(f"activity:{text}")

    def _append_log(self, line: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line + "\n")
        if int(self.log_text.index("end-1c").split(".")[0]) > MAX_LOG_LINES:
            self.log_text.delete("1.0", f"{MAX_LOG_LINES // 3}.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _poll(self) -> None:
        while True:
            try:
                command = self._commands.get_nowait()
            except queue.Empty:
                break
            if command == "show":
                self.show()
            elif command == "quit":
                self.quit()
                return
            elif command.startswith("activity:"):
                self.activity_var.set(command[len("activity:"):])

        while True:
            try:
                self._append_log(LOG_QUEUE.get_nowait())
            except queue.Empty:
                break

        paused = self.app.is_paused
        self.state_var.set("已暂停" if paused else "监听中")
        self.status_dot.configure(foreground="#d97706" if paused else "#16a34a")
        self.root.after(120, self._poll)

    # ------------------------------------------------------------ window state
    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def hide(self) -> None:
        self.root.withdraw()
        if not self._hidden_hint_shown:
            self._hidden_hint_shown = True
            try:
                self._tray.notify("仍在后台运行，双击托盘图标可以重新打开设置。", "GameVoiceTyper")
            except Exception:
                pass

    def quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        try:
            self.app.shutdown()
        finally:
            self.root.destroy()

    def start_tray(self) -> None:
        self._tray = create_tray(
            self.app,
            self.config_path,
            on_open_settings=lambda: self._commands.put("show"),
            log_path=log_directory(self.config_path.parent) / "GameVoiceTyper.log",
        )
        try:
            # run_detached() is the supported way to share the process with
            # another main loop (Tk here). It must be called from this thread.
            self._tray.run_detached()
        except Exception:
            logger.warning("托盘改为独立线程运行", exc_info=True)
            threading.Thread(target=self._tray.run, name="tray", daemon=True).start()

    def run(self, start_hidden: bool = False) -> None:
        if start_hidden:
            self.hide()
        self.root.mainloop()


def launch(app, config_path: Path, start_hidden: bool = False) -> int:
    window = SettingsWindow(app, config_path)
    window.start_tray()
    window.run(start_hidden=start_hidden)
    return 0
