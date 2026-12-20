"""Subtitle Translate 桌面界面（Tkinter）。

界面结构：
  ① 本机分析：显卡 / 显存预算 / 内存 / 推理后端 + 推荐本地模型（可拉取）
  ② 字幕任务：拖入电影文件（或点击选择）+ 源语言（自动 / 英语 / 日语）+ 双语开关
  ③ 进度与日志：阶段状态、进度条、日志、生成/取消/打开输出文件夹
"""

import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import tkinter.font as tkfont

from . import __version__
from .core import calibration, model_table, storage
from .core.errors import CancelledError, EmbedError, PipelineError

# 配色（浅色卡片风格）
BG = "#eef1f7"
CARD = "#ffffff"
BORDER = "#dfe4ee"
FG = "#111827"
MUTED = "#64748b"
ACCENT = "#4f46e5"
ACCENT_D = "#4338ca"
ACCENT_SOFT = "#eef2ff"
OK = "#047857"
OK_BG = "#ecfdf5"
WARN = "#b45309"
WARN_BG = "#fffbeb"
ERR = "#dc2626"
ERR_BG = "#fef2f2"
LOG_BG = "#0b1220"
LOG_FG = "#dbe3f0"

VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".ts", ".wmv", ".flv"}
SRC_LANGS = {"自动检测": None, "英语": "en", "日语": "ja"}
ASR_MODELS = {"自动（推荐）": "auto", "large-v3（最准）": "large-v3", "medium（均衡）": "medium", "small（较快）": "small"}


def _fmt_size(num_bytes):
    try:
        num = float(num_bytes)
    except (TypeError, ValueError):
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if num < 1024 or unit == "GB":
            return f"{num:.1f} {unit}" if unit != "B" else f"{int(num)} B"
        num /= 1024
    return ""


def _short_path(path, limit=44):
    """过长路径居中省略，便于在底栏显示。"""
    path = str(path or "")
    if len(path) <= limit:
        return path
    head = max(4, limit // 3)
    tail = limit - head - 1
    return path[:head] + "…" + path[-tail:]


class ProgressBar(tk.Canvas):
    def __init__(self, master, height=8):
        super().__init__(master, height=height, bg="#e8ebf4", highlightthickness=0, bd=0)
        self._value = 0.0
        self.bind("<Configure>", lambda _e: self._draw())

    def set(self, value):
        self._value = max(0.0, min(100.0, float(value)))
        self._draw()

    def _draw(self):
        self.delete("all")
        width = self.winfo_width()
        height = self.winfo_height()
        if width <= 2:
            return
        bar = int(width * self._value / 100.0)
        if bar > 0:
            self.create_rectangle(0, 0, bar, height, fill=ACCENT, outline="")


class _Callbacks:
    """把流水线回调转发到 UI 队列（线程安全）。"""

    def __init__(self, q, cancel_evt):
        self.q = q
        self.cancel_evt = cancel_evt

    def stage(self, text):
        self.q.put(("stage", text))

    def log(self, text):
        self.q.put(("log", text))

    def progress(self, pct):
        self.q.put(("progress", pct))

    def cancelled(self):
        return self.cancel_evt.is_set()


class SubtitleApp:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.running = False
        self.cancel_evt = threading.Event()
        self.gpu_info = None
        self.ollama_state = {"running": False, "version": "", "error": ""}
        self.local_names = set()
        self.models = []
        self.display_to_model = {}
        self.calibrated = {}
        self.available_mb = 0
        self.video_path = None
        self.outputs = []
        self.out_dir = None
        self._last_job = None
        self._pull_log_mark = -1
        self._pull_status = ""
        self._wizard = None
        self._wizard_shown = False
        self._bar_open = False

        self.family = "TkDefaultFont"
        try:
            families = set(tkfont.families())
            for cand in ("Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Noto Sans CJK SC",
                         "Source Han Sans SC", "WenQuanYi Micro Hei", "DejaVu Sans"):
                if cand in families:
                    self.family = cand
                    break
            for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
                try:
                    tkfont.nametofont(name).configure(family=self.family, size=10)
                except Exception:
                    pass
        except Exception:
            pass

        self._setup_window()
        self._build_ui()
        self._refresh_download_label()
        self._hook_dnd()
        mock_video = os.environ.get("OLLAMA_SUBTITLE_MOCK_VIDEO")
        if mock_video:
            self.root.after(350, lambda p=mock_video: self._set_video(p) if os.path.isfile(p) else None)
        self._start_analysis()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(120, self._poll)

    # ------------------------------------------------------------------ #
    # 基础
    # ------------------------------------------------------------------ #
    def font(self, size=10, bold=False):
        return (self.family, size, "bold" if bold else "normal")

    def _setup_window(self):
        self.root.title(f"Subtitle Translate v{__version__} · 本地电影字幕工作台")
        self.root.configure(bg=BG)
        width, height = 1040, 860
        try:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            x = max(0, (sw - width) // 2)
            y = max(0, (sh - height) // 3)
            self.root.geometry(f"{width}x{height}+{x}+{y}")
        except Exception:
            self.root.geometry(f"{width}x{height}")
        self.root.minsize(960, 760)

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "TCombobox", fieldbackground=CARD, background=CARD, foreground=FG,
            arrowcolor=MUTED, bordercolor=BORDER, lightcolor=CARD, darkcolor=CARD,
            selectbackground=ACCENT_SOFT, selectforeground=FG, padding=5,
        )
        style.map("TCombobox", fieldbackground=[("readonly", CARD)], foreground=[("readonly", FG)])
        self.root.option_add("*TCombobox*Listbox.background", CARD)
        self.root.option_add("*TCombobox*Listbox.foreground", FG)
        self.root.option_add("*TCombobox*Listbox.selectBackground", ACCENT_SOFT)
        self.root.option_add("*TCombobox*Listbox.selectForeground", FG)
        self.root.option_add("*TCombobox*Listbox.font", self.font(10))

    def _build_ui(self):
        # ---------------- 顶栏 ---------------- #
        header = tk.Frame(self.root, bg=CARD)
        header.pack(fill="x")
        tk.Frame(self.root, bg=BORDER, height=1).pack(fill="x")
        hinner = tk.Frame(header, bg=CARD)
        hinner.pack(fill="x", padx=22, pady=13)

        logo = tk.Canvas(hinner, width=38, height=38, bg=CARD, highlightthickness=0)
        logo.pack(side="left")
        logo.create_rectangle(1, 1, 37, 37, fill=ACCENT, outline="")
        logo.create_text(19, 19, text="字", fill="#ffffff", font=self.font(15, True))

        title_box = tk.Frame(hinner, bg=CARD)
        title_box.pack(side="left", padx=12)
        tk.Label(title_box, text="Subtitle Translate", bg=CARD, fg=FG, font=self.font(14, True)).pack(anchor="w")
        tk.Label(title_box, text=f"本地电影字幕工作台 · 英语 / 日语 → 简体中文 · 全程离线 · v{__version__}",
                 bg=CARD, fg=MUTED, font=self.font(9)).pack(anchor="w", pady=(2, 0))

        self.badge = tk.Label(hinner, text="正在检测本机环境…", bg=ACCENT_SOFT, fg=ACCENT,
                              font=self.font(9), padx=12, pady=5)
        self.badge.pack(side="right")

        # 固定在底部的操作栏（窗口变矮时按钮始终可见）
        footer = tk.Frame(self.root, bg=CARD)
        footer.pack(side="bottom", fill="x")
        finner = tk.Frame(footer, bg=CARD)
        finner.pack(fill="x", padx=22, pady=11)
        tk.Frame(self.root, bg=BORDER, height=1).pack(side="bottom", fill="x")

        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=18, pady=14)

        # ---------------- ① 本机分析 ---------------- #
        outer1 = tk.Frame(body, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        outer1.pack(fill="x", pady=(0, 10))
        c1 = tk.Frame(outer1, bg=CARD)
        c1.pack(fill="both", expand=True, padx=16, pady=12)

        head1 = tk.Frame(c1, bg=CARD)
        head1.pack(fill="x")
        tk.Label(head1, text="① 本机分析", bg=CARD, fg=FG, font=self.font(11, True)).pack(side="left")
        self.btn_refresh = tk.Button(
            head1, text="重新检测", command=self._start_analysis, bg=ACCENT_SOFT, fg=ACCENT,
            activebackground="#e0e7ff", activeforeground=ACCENT, relief="flat",
            font=self.font(9), padx=10, pady=3, cursor="hand2",
        )
        self.btn_refresh.pack(side="right")

        cols = tk.Frame(c1, bg=CARD)
        cols.pack(fill="x", pady=(10, 0))
        cols.grid_columnconfigure(0, weight=0, minsize=300)
        cols.grid_columnconfigure(1, weight=1)

        # Ollama 就绪提示条（未安装 / 未启动时显示；就绪后隐藏）
        self.ollama_bar = tk.Frame(c1, bg=WARN_BG, highlightbackground="#fde68a", highlightthickness=1)
        self.lbl_ollama_bar = tk.Label(
            self.ollama_bar, text="", bg=WARN_BG, fg=WARN, font=self.font(9),
            anchor="w", justify="left", wraplength=620,
        )
        self.lbl_ollama_bar.pack(side="left", padx=(10, 8), pady=7, fill="x", expand=True)
        self.btn_ollama_action = tk.Button(
            self.ollama_bar, text="一键安装 Ollama", command=self._on_ollama_bar_action,
            bg=ACCENT, fg="#ffffff", activebackground=ACCENT_D, activeforeground="#ffffff",
            disabledforeground="#e0e7ff", relief="flat", font=self.font(9, True),
            padx=12, pady=4, cursor="hand2",
        )
        self.btn_ollama_action.pack(side="right", padx=8, pady=5)


        left = tk.Frame(cols, bg=CARD)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 14))
        self.var_gpu = tk.StringVar(value="检测中…")
        self.var_vram = tk.StringVar(value="检测中…")
        self.var_mem = tk.StringVar(value="检测中…")
        self.var_backend = tk.StringVar(value="检测中…")
        rows = [("显卡", self.var_gpu), ("显存预算", self.var_vram), ("系统内存", self.var_mem), ("推理后端", self.var_backend)]
        for r, (key, var) in enumerate(rows):
            tk.Label(left, text=key, bg=CARD, fg=MUTED, font=self.font(9), width=7, anchor="w").grid(
                row=r, column=0, sticky="w", pady=3)
            tk.Label(left, textvariable=var, bg=CARD, fg=FG, font=self.font(10), anchor="w").grid(
                row=r, column=1, sticky="w", pady=3)
        left.grid_columnconfigure(1, weight=1)
        self.lbl_gpu_reason = tk.Label(left, text="", bg=CARD, fg=ERR, font=self.font(9),
                                       anchor="w", justify="left", wraplength=360)
        self.lbl_gpu_reason.grid(row=4, column=0, columnspan=2, sticky="w", pady=(4, 0))

        right = tk.Frame(cols, bg=CARD)
        right.grid(row=0, column=1, sticky="nsew", padx=(14, 0))
        tk.Label(right, text="推荐本地模型（按可用显存计算）", bg=CARD, fg=MUTED, font=self.font(9)).pack(anchor="w")
        self.cmb_model = ttk.Combobox(right, state="readonly", font=self.font(10), values=[])
        self.cmb_model.pack(fill="x", pady=(4, 7))
        self.cmb_model.bind("<<ComboboxSelected>>", lambda _e: self._on_model_selected())
        self.var_uncensored = tk.BooleanVar(value=False)
        self.chk_uncensored = tk.Checkbutton(
            right, text="无审查版本（abliterated 社区镜像 · 非官方，减少台词拒译）",
            variable=self.var_uncensored, command=self._on_uncensored_toggle,
            bg=CARD, activebackground=CARD, fg=FG, font=self.font(9),
            selectcolor=CARD, highlightthickness=0, bd=0, cursor="hand2",
            anchor="w", justify="left",
        )
        self.chk_uncensored.pack(anchor="w", pady=(0, 7))
        mrow = tk.Frame(right, bg=CARD)
        mrow.pack(fill="x")
        self.var_model_status = tk.StringVar(value="等待检测结果…")
        self.lbl_model_status = tk.Label(mrow, textvariable=self.var_model_status, bg=CARD, fg=MUTED,
                                         font=self.font(9), anchor="w")
        self.lbl_model_status.pack(side="left", fill="x", expand=True)
        self.btn_pull = tk.Button(
            mrow, text="拉取模型", command=self._on_pull_click, bg="#f1f5f9", fg="#94a3b8",
            activebackground="#e0e7ff", activeforeground=ACCENT, relief="flat",
            font=self.font(9), padx=12, pady=4, cursor="hand2", state="disabled",
            disabledforeground="#94a3b8",
        )
        self.btn_pull.pack(side="right")
        self.var_model_hint = tk.StringVar(value="")
        tk.Label(right, textvariable=self.var_model_hint, bg=CARD, fg=MUTED, font=self.font(8),
                 anchor="w", justify="left", wraplength=560).pack(anchor="w", pady=(6, 0))

        # ---------------- ② 字幕任务 ---------------- #
        outer2 = tk.Frame(body, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        outer2.pack(fill="x", pady=(0, 10))
        c2 = tk.Frame(outer2, bg=CARD)
        c2.pack(fill="both", expand=True, padx=16, pady=12)
        head2 = tk.Frame(c2, bg=CARD)
        head2.pack(fill="x")
        tk.Label(head2, text="② 字幕任务", bg=CARD, fg=FG, font=self.font(11, True)).pack(side="left")
        tk.Label(head2, text="输出：与视频同目录 · SRT（UTF-8）", bg=CARD, fg=MUTED, font=self.font(9)).pack(side="right")

        self.drop_canvas = tk.Canvas(c2, height=104, bg="#fafbff", highlightthickness=0, bd=0, cursor="hand2")
        self.drop_canvas.pack(fill="x", pady=(10, 10))
        self.drop_canvas.bind("<Configure>", lambda _e: self._draw_drop())
        self.drop_canvas.bind("<Button-1>", lambda _e: self._choose_file())

        opts = tk.Frame(c2, bg=CARD)
        opts.pack(fill="x")
        tk.Label(opts, text="源语言", bg=CARD, fg=MUTED, font=self.font(9)).pack(side="left")
        self.var_src = tk.StringVar(value="自动检测")
        self.cmb_src = ttk.Combobox(opts, textvariable=self.var_src, values=list(SRC_LANGS.keys()),
                                    state="readonly", font=self.font(10), width=9)
        self.cmb_src.pack(side="left", padx=(6, 16))

        tk.Label(opts, text="语音识别模型", bg=CARD, fg=MUTED, font=self.font(9)).pack(side="left")
        self.var_asr = tk.StringVar(value="自动（推荐）")
        self.cmb_asr = ttk.Combobox(opts, textvariable=self.var_asr, values=list(ASR_MODELS.keys()),
                                    state="readonly", font=self.font(10), width=16)
        self.cmb_asr.pack(side="left", padx=(6, 16))

        self.var_bilingual = tk.BooleanVar(value=True)
        tk.Checkbutton(
            opts, text="双语字幕（原文 + 中文）", variable=self.var_bilingual, bg=CARD,
            activebackground=CARD, fg=FG, font=self.font(9), selectcolor=CARD,
            highlightthickness=0, bd=0, cursor="hand2",
        ).pack(side="left")

        tk.Label(opts, text="译为：简体中文", bg=CARD, fg=MUTED, font=self.font(9)).pack(side="right")

        # ---------------- ③ 进度与日志 ---------------- #
        outer3 = tk.Frame(body, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        outer3.pack(fill="both", expand=True)
        c3 = tk.Frame(outer3, bg=CARD)
        c3.pack(fill="both", expand=True, padx=16, pady=12)

        head3 = tk.Frame(c3, bg=CARD)
        head3.pack(fill="x")
        tk.Label(head3, text="③ 进度与日志", bg=CARD, fg=FG, font=self.font(11, True)).pack(side="left")
        self.lbl_pct = tk.Label(head3, text="0%", bg=CARD, fg=MUTED, font=self.font(9))
        self.lbl_pct.pack(side="right")

        self.bar = ProgressBar(c3, height=8)
        self.bar.pack(fill="x", pady=(8, 8))

        self.var_stage = tk.StringVar(value="等待任务：把电影文件拖入上方区域，选择语言后点击「生成字幕」")
        tk.Label(c3, textvariable=self.var_stage, bg=CARD, fg=FG, font=self.font(10), anchor="w").pack(
            fill="x", pady=(0, 6))

        log_wrap = tk.Frame(c3, bg=LOG_BG)
        log_wrap.pack(fill="both", expand=True)
        self.txt_log = tk.Text(log_wrap, height=8, bg=LOG_BG, fg=LOG_FG, insertbackground="#ffffff",
                               relief="flat", bd=0, font=("Consolas", 9), wrap="word",
                               padx=10, pady=8, state="disabled", highlightthickness=0)
        scroll = tk.Scrollbar(log_wrap, command=self.txt_log.yview)
        self.txt_log.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.txt_log.pack(side="left", fill="both", expand=True)

        bottom = finner
        self.btn_open = tk.Button(
            bottom, text="打开输出文件夹", command=self._open_output, state="disabled",
            bg="#f1f5f9", fg="#94a3b8", activebackground="#e0e7ff", activeforeground=ACCENT,
            disabledforeground="#94a3b8", relief="flat", font=self.font(10), padx=14, pady=7, cursor="hand2",
        )
        self.btn_open.pack(side="left")

        self.btn_embed = tk.Button(
            bottom, text="字幕写入视频", command=self._on_embed, state="disabled",
            bg="#f1f5f9", fg="#94a3b8", activebackground="#d1fae5", activeforeground=OK,
            disabledforeground="#94a3b8", relief="flat", font=self.font(10), padx=14, pady=7, cursor="hand2",
        )
        self.btn_embed.pack(side="left", padx=(10, 0))

        self.btn_dl = tk.Button(
            bottom, text="更改下载位置…", command=self._on_change_download_dir,
            bg=ACCENT_SOFT, fg=ACCENT, activebackground="#e0e7ff", activeforeground=ACCENT,
            disabledforeground="#94a3b8", relief="flat", font=self.font(10), padx=12, pady=7, cursor="hand2",
        )
        self.btn_dl.pack(side="left", padx=(10, 0))
        self.var_dl = tk.StringVar(value="")
        self.lbl_dl = tk.Label(bottom, textvariable=self.var_dl, bg=CARD, fg=MUTED,
                               font=self.font(9), anchor="w")
        self.lbl_dl.pack(side="left", padx=(10, 0))

        self.btn_go = tk.Button(
            bottom, text="生成字幕", command=self._on_go, state="disabled",
            bg="#c7d2fe", fg="#ffffff", activebackground=ACCENT_D, activeforeground="#ffffff",
            disabledforeground="#ffffff", relief="flat", font=self.font(11, True),
            padx=28, pady=8, cursor="hand2",
        )
        self.btn_go.pack(side="right")

        self.btn_cancel = tk.Button(
            bottom, text="取消", command=self._on_cancel, state="disabled",
            bg="#fee2e2", fg=ERR, activebackground="#fecaca", activeforeground=ERR,
            disabledforeground="#fca5a5", relief="flat", font=self.font(10), padx=16, pady=8, cursor="hand2",
        )

        self._draw_drop()

    # ------------------------------------------------------------------ #
    # 拖放区绘制
    # ------------------------------------------------------------------ #
    def _draw_drop(self):
        canvas = self.drop_canvas
        canvas.delete("all")
        width = max(canvas.winfo_width(), 200)
        height = max(canvas.winfo_height(), 100)
        has_file = bool(self.video_path and os.path.isfile(self.video_path))
        outline = ACCENT if has_file else "#c7cfe0"
        canvas.create_rectangle(6, 6, width - 6, height - 6, outline=outline, dash=(6, 4), width=1.5)
        if has_file:
            name = os.path.basename(self.video_path)
            try:
                size_txt = _fmt_size(os.path.getsize(self.video_path))
            except OSError:
                size_txt = ""
            canvas.create_text(width / 2, height * 0.32, text=name, fill=FG, font=self.font(11, True),
                               width=width - 70, anchor="center")
            canvas.create_text(width / 2, height * 0.56,
                               text=f"{size_txt} · 点击可重新选择文件", fill=MUTED,
                               font=self.font(9), anchor="center")
            canvas.create_text(width / 2, height * 0.76,
                               text="已就绪：点击右下角「生成字幕」开始", fill=ACCENT,
                               font=self.font(9), anchor="center")
        else:
            canvas.create_text(width / 2, height * 0.36, text="把电影文件拖到这里", fill=FG,
                               font=self.font(12, True), anchor="center")
            canvas.create_text(width / 2, height * 0.66,
                               text="或点击此处选择文件 · 支持 MP4 / MKV / MOV / AVI / WebM",
                               fill=MUTED, font=self.font(9), anchor="center")

    # ------------------------------------------------------------------ #
    # 日志
    # ------------------------------------------------------------------ #
    def _log(self, message):
        stamp = time.strftime("%H:%M:%S")
        self.txt_log.configure(state="normal")
        self.txt_log.insert("end", f"[{stamp}] {message}\n")
        # 控制日志长度
        try:
            lines = int(self.txt_log.index("end-1c").split(".")[0])
            if lines > 600:
                self.txt_log.delete("1.0", f"{lines - 500}.0")
        except Exception:
            pass
        self.txt_log.see("end")
        self.txt_log.configure(state="disabled")

    # ------------------------------------------------------------------ #
    # 拖放 / 选择文件
    # ------------------------------------------------------------------ #
    def _hook_dnd(self):
        try:
            from . import dnd
            dnd.hook_dropfiles(self.root, self._on_drop_files)
        except Exception:
            pass

    def _on_drop_files(self, files):
        for path in files or []:
            if path and os.path.isfile(path):
                self._set_video(path)
                break

    def _choose_file(self):
        if self.running:
            return
        path = filedialog.askopenfilename(
            title="选择电影文件",
            filetypes=[("电影文件", "*.mp4 *.mkv *.mov *.avi *.webm *.m4v *.ts *.wmv *.flv"), ("所有文件", "*.*")],
        )
        if path:
            self._set_video(path)

    def _set_video(self, path):
        if self.running:
            return
        ext = os.path.splitext(path)[1].lower()
        if ext not in VIDEO_EXTS:
            messagebox.showwarning("不支持的文件", "请拖入视频文件（MP4 / MKV / MOV / AVI / WebM 等）。")
            return
        self.video_path = os.path.abspath(path)
        self.outputs = []
        self._last_job = None
        self._set_open_enabled(False)
        self._draw_drop()
        self._log(f"已选择视频：{self.video_path}")
        self._refresh_controls()

    # ------------------------------------------------------------------ #
    # 本机分析
    # ------------------------------------------------------------------ #
    def _start_analysis(self):
        if self.running:
            return
        self.btn_refresh.configure(state="disabled")
        self.badge.configure(text="正在检测本机环境…", bg=ACCENT_SOFT, fg=ACCENT)
        self.var_gpu.set("检测中…")
        self.var_vram.set("检测中…")
        self.var_mem.set("检测中…")
        self.var_backend.set("检测中…")
        self._log("开始检测本机硬件与 Ollama 状态…")
        threading.Thread(target=self._analysis_worker, daemon=True).start()

    def _analysis_worker(self):
        from .core import gpu as gpu_mod
        from .core import ollama as ollama_mod
        try:
            if os.environ.get("OLLAMA_SUBTITLE_MOCK") == "1":
                info = {
                    "platform": "win32", "mem_total_mb": 32768, "mem_avail_mb": 20480,
                    "discrete": True, "tier": "T0", "budget_mb": 11776, "available_mb": 11264,
                    "primary": {"name": "NVIDIA GeForce RTX 3060", "dedicated_mb": 12288, "vendor": "nvidia"},
                    "adapters": [], "source": "mock", "reason": "",
                }
                ost = {"running": True, "version": "0.12.0", "error": ""}
                names = set(x.strip() for x in os.environ.get(
                    "OLLAMA_SUBTITLE_MOCK_LOCAL", "qwen2.5:14b,qwen2.5:14b:latest").split(",") if x.strip())
            else:
                info = gpu_mod.analyze()
                ost = ollama_mod.status()
                names = set()
                if ost.get("running"):
                    try:
                        names = ollama_mod.Client().local_names(timeout=5)
                    except Exception:
                        names = set()
            self.q.put(("analysis", {"gpu": info, "ollama": ost, "local": names}))
        except Exception as exc:
            self.q.put(("analysis", {
                "gpu": None,
                "ollama": {"running": False, "version": "", "error": str(exc), "cli": None},
                "local": set(),
            }))

    def _handle_analysis(self, payload):
        from .core import gpu as gpu_mod
        info = payload.get("gpu")
        self.ollama_state = payload.get("ollama") or self.ollama_state
        self.local_names = payload.get("local") or set()
        self.gpu_info = info
        self.available_mb = int(info.get("available_mb", 0)) if (info and info.get("discrete")) else 0
        self.calibrated = calibration.load()
        self.btn_refresh.configure(state="normal")

        if info and info.get("discrete"):
            primary = info.get("primary") or {}
            self.var_gpu.set(str(primary.get("name", "未知显卡")))
            self.var_vram.set(f"{primary.get('dedicated_mb', 0) / 1024:.0f} GB 显存 · 可规划 {info.get('available_mb', 0) / 1024:.1f} GB")
            self.var_mem.set(f"{info.get('mem_total_mb', 0) / 1024:.1f} GB（可用 {info.get('mem_avail_mb', 0) / 1024:.1f} GB）")
            self.var_backend.set(gpu_mod.tier_label(info.get("tier")))
            self.lbl_gpu_reason.configure(text="")
            note = ("推荐依据：可用显存扣 512MB 预留后，按 Q4 权重 + KV 缓存 + 计算缓冲估算；实际占用以 Ollama 加载为准。"
                    "勾选「无审查版本」会换成同规格 abliterated 镜像（社区维护，显存预算不变）。")
            if info.get("tier") == "T1" or info.get("tier") == "T2":
                note += "\n注意：非 NVIDIA 显卡的语音识别只能使用 CPU（速度较慢），翻译走 Vulkan（实验）。"
            self.var_model_hint.set(note)

            self.models = model_table.recommend(int(info.get("available_mb", 0)))
            self.display_to_model = {}
            displays = self._populate_models()
            if displays:
                chosen = self._current_model() or {}
                self._log(f"检测到 {primary.get('name')}（{primary.get('dedicated_mb', 0)}MB 显存），推荐模型 {chosen.get('tag')}")
            else:
                self.cmb_model.set("")
                self.var_model_status.set("当前显存过低，没有可用模型")
                self.lbl_model_status.configure(fg=ERR)
        else:
            self.var_gpu.set("未检测到独立显卡")
            self.var_vram.set("—")
            self.var_mem.set(f"{info.get('mem_total_mb', 0) / 1024:.1f} GB" if info else "—")
            self.var_backend.set("—")
            self.lbl_gpu_reason.configure(text=(info or {}).get("reason") or "仅支持带独立显卡的 Windows PC")
            self.models = []
            self.display_to_model = {}
            self.cmb_model.configure(values=[])
            self.cmb_model.set("")
            self.chk_uncensored.configure(state="disabled")
            self.var_model_status.set("不可用（需要独立显卡）")
            self.lbl_model_status.configure(fg=MUTED)
            self.var_model_hint.set("本项目仅支持带独立显卡的 Windows 10/11 x64 电脑（NVIDIA / AMD / Intel Arc 独显）。")
            self._log("未检测到符合要求的独立显卡，无法开始生成字幕。")

        self._update_badge()
        self._update_model_state()
        self._update_ollama_bar()

        # 首次启动若既没有 Ollama 服务也没有可执行文件，自动弹出启用向导
        if (os.environ.get("OLLAMA_SUBTITLE_MOCK") != "1"
                and not self.ollama_state.get("running")
                and not self.ollama_state.get("cli")
                and not self._wizard_shown):
            self._wizard_shown = True
            self.root.after(350, self._open_install_wizard)

    def _update_badge(self):
        gpu_ok = bool(self.gpu_info and self.gpu_info.get("discrete"))
        running = bool(self.ollama_state.get("running"))
        if gpu_ok and running:
            ver = self.ollama_state.get("version") or ""
            self.badge.configure(text=f"● 就绪 · Ollama {ver}".strip(), bg=OK_BG, fg=OK)
        elif gpu_ok and not running:
            self.badge.configure(text="● 独立显卡就绪 · Ollama 未启动", bg=WARN_BG, fg=WARN)
        elif self.gpu_info is None:
            self.badge.configure(text="检测失败", bg=ERR_BG, fg=ERR)
        else:
            self.badge.configure(text="● 不支持 · 未检测到独立显卡", bg=ERR_BG, fg=ERR)

    # ------------------------------------------------------------------ #
    # Ollama 启用向导 / 一键安装
    # ------------------------------------------------------------------ #
    def _resize_for_bar(self, delta):
        """提示条出现/隐藏时同步调整窗口高度，避免下方日志区被挤压。"""
        try:
            self.root.update_idletasks()
            width = max(self.root.winfo_width(), 960)
            height = self.root.winfo_height()
            max_h = max(760, self.root.winfo_screenheight() - 80)
            new_h = max(760, min(max_h, height + delta))
            self.root.geometry(f"{width}x{new_h}+{self.root.winfo_x()}+{self.root.winfo_y()}")
        except Exception:
            pass

    def _update_ollama_bar(self):
        if os.environ.get("OLLAMA_SUBTITLE_MOCK") == "1" or self.ollama_state.get("running"):
            if self._bar_open:
                self.ollama_bar.pack_forget()
                self._bar_open = False
                self._resize_for_bar(-56)
            return
        cli = self.ollama_state.get("cli")
        if cli:
            self.lbl_ollama_bar.configure(
                text=f"已检测到 Ollama（{cli}），但本地服务尚未启动。")
            self.btn_ollama_action.configure(text="启动 Ollama", command=self._start_ollama_service)
        else:
            self.lbl_ollama_bar.configure(
                text="未检测到 Ollama 本地推理服务（生成字幕需要）。可一键下载官方 Windows 版（约 1.8 GB，"
                     "安装到程序 runtime 目录，不需要管理员权限）。")
            self.btn_ollama_action.configure(text="一键安装 Ollama", command=self._open_install_wizard)
        if not self._bar_open:
            self.ollama_bar.pack(fill="x", pady=(10, 0))
            self._bar_open = True
            self._resize_for_bar(56)
        self.btn_ollama_action.configure(state="disabled" if self.running else "normal")

    def _on_ollama_bar_action(self):
        if self.running:
            return
        if self.ollama_state.get("cli"):
            self._start_ollama_service()
        else:
            self._open_install_wizard()

    def _open_install_wizard(self):
        if self.running:
            return
        try:
            if self._wizard is not None and self._wizard.winfo_exists():
                self._wizard.lift()
                self._wizard.focus_force()
                return
        except Exception:
            pass
        self._wizard = OllamaInstallDialog(self.root, self._on_ollama_installed, self._log)

    def _on_ollama_installed(self, result):
        self._wizard = None
        version = (result or {}).get("version") or ""
        self._log(f"[完成] Ollama 已安装并启动{(' · ' + version) if version else ''}")
        self.var_stage.set("Ollama 已就绪，正在重新检测本机环境…")
        self._wizard_shown = True
        self._start_analysis()

    def _start_ollama_service(self):
        if self.running or getattr(self, "_starting_ollama", False):
            return
        self._starting_ollama = True
        self.btn_ollama_action.configure(state="disabled")
        self.var_stage.set("正在启动 Ollama 服务…")
        self._log("正在启动 Ollama 服务…")

        def work():
            from .core import ollama
            try:
                ver = ollama.ensure_service(timeout=40)
                self.q.put(("ollama_ready", ver))
            except Exception as exc:
                self.q.put(("ollama_start_error", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _ensure_ollama_or_wizard(self):
        """服务未就绪时给出对应引导；返回 True 表示当前可用。"""
        if self.ollama_state.get("running") or os.environ.get("OLLAMA_SUBTITLE_MOCK") == "1":
            return True
        if self.ollama_state.get("cli"):
            if messagebox.askyesno("Ollama 未启动", "已安装 Ollama，但本地服务没有运行。\n是否现在启动？"):
                self._start_ollama_service()
        else:
            if messagebox.askyesno(
                "需要安装 Ollama",
                "生成中文字幕需要本地的 Ollama 推理服务。\n"
                "是否打开「一键安装 Ollama」向导？\n\n"
                "向导会下载官方 Windows 安装包（约 1.8 GB），自动解压并启动。",
            ):
                self._open_install_wizard()
        return False

    # ------------------------------------------------------------------ #
    # 模型选择 / 拉取
    # ------------------------------------------------------------------ #
    def _current_model(self):
        label = self.cmb_model.get()
        return self.display_to_model.get(label)

    def _populate_models(self, keep_base_tag=None):
        """按「无审查」开关重建下拉项；返回显示标签列表。"""
        unc = bool(self.var_uncensored.get())
        current_base = keep_base_tag
        if current_base is None:
            cur = self._current_model()
            if cur:
                current_base = cur.get("base_tag") or cur.get("tag")
        self.display_to_model = {}
        displays = []
        for base in self.models:
            m = model_table.with_variant(base, unc)
            hit = calibration.lookup(self.calibrated, m["tag"])
            if hit and self.available_mb:
                # 用上次拉取记录的实际体积替换估算值，并按新体积重新判定档位
                m["weights_mb"] = int(hit["size_mb"])
                m["calibrated"] = True
                plan = model_table.plan_model(m, self.available_mb)
                if not plan:
                    continue
                m.update(plan)
            mode_txt = "" if m["mode"] == "gpu_only" else " · 混合（较慢）"
            extra = " · 无审查" if m.get("uncensored") else ""
            label = f"{m['tag']}    需 {m['need_mb'] / 1024:.1f} GB · 上下文 {m['ctx']}{mode_txt}{extra}"
            displays.append(label)
            self.display_to_model[label] = m
        self.cmb_model.configure(values=displays)
        if not displays:
            self.cmb_model.set("")
            return displays
        sel = 0
        if current_base:
            for i, lab in enumerate(displays):
                m = self.display_to_model[lab]
                if (m.get("base_tag") or m["tag"]) == current_base:
                    sel = i
                    break
        self.cmb_model.current(sel)
        return displays

    def _on_model_selected(self):
        self._update_model_state()

    def _on_uncensored_toggle(self):
        if self.running:
            return
        displays = self._populate_models()
        if displays:
            chosen = self._current_model() or {}
            if chosen.get("uncensored"):
                self._log(f"模型版本：无审查（{chosen['tag']}），显存预算按同规格估算")
                base_tag = chosen.get("base_tag")
                if base_tag and base_tag in self.local_names:
                    self._log(f"[提示] 标准版 {base_tag} 已安装；镜像需单独下载，并再占约 "
                              f"{chosen['weights_mb'] / 1024:.1f} GB 磁盘")
            else:
                self._log(f"模型版本：标准（{chosen.get('tag')}）")
        self._update_model_state()

    def _update_model_state(self):
        model = self._current_model()
        if not model:
            self.var_model_status.set("—")
            self.lbl_model_status.configure(fg=MUTED)
            self._refresh_controls()
            return
        local = model["tag"] in self.local_names or (model["tag"] + ":latest") in self.local_names
        if local:
            self.var_model_status.set("✓ 本机已安装，可直接生成字幕")
            self.lbl_model_status.configure(fg=OK)
        else:
            self.var_model_status.set(f"未下载（约 {model['weights_mb'] / 1024:.1f} GB）")
            self.lbl_model_status.configure(fg=WARN)
        self._refresh_controls()

    def _refresh_controls(self):
        busy = self.running
        self.btn_refresh.configure(state="disabled" if busy else "normal")
        self.btn_refresh.configure(bg="#f1f5f9" if busy else ACCENT_SOFT, fg="#94a3b8" if busy else ACCENT)
        self.cmb_src.configure(state="disabled" if busy else "readonly")
        self.cmb_asr.configure(state="disabled" if busy else "readonly")
        self.cmb_model.configure(state="disabled" if (busy or not self.models) else "readonly")
        self.chk_uncensored.configure(state="disabled" if (busy or not self.models) else "normal")
        self.btn_dl.configure(state="disabled" if (busy or getattr(self, "_starting_ollama", False)) else "normal")
        self._update_embed_button()
        if busy:
            # 仅在有任务时显示"取消"，避免空闲时出现一个粉色的假按钮
            if not self.btn_cancel.winfo_ismapped():
                self.btn_cancel.pack(side="right", padx=(0, 8))
            self.btn_cancel.configure(state="normal", bg="#fee2e2", fg=ERR)
        else:
            self.btn_cancel.pack_forget()
            self.btn_cancel.configure(state="disabled")
        can_go = self._can_go()
        self.btn_go.configure(state="normal" if can_go else "disabled",
                              bg=ACCENT if can_go else "#c7d2fe", fg="#ffffff")
        if self.ollama_bar.winfo_ismapped():
            self.btn_ollama_action.configure(state="disabled" if busy else "normal")
        self._update_pull_button()

    def _can_go(self):
        if self.running:
            return False
        if not self.video_path or not os.path.isfile(self.video_path):
            return False
        if not (self.gpu_info and self.gpu_info.get("discrete")):
            return False
        if not self.ollama_state.get("running"):
            return False
        return self._current_model() is not None

    def _update_pull_button(self):
        model = self._current_model()
        gray = {"bg": "#f1f5f9", "fg": "#94a3b8"}
        soft = {"bg": ACCENT_SOFT, "fg": ACCENT}
        if not model:
            self.btn_pull.configure(state="disabled", text="拉取模型", **gray)
            return
        local = model["tag"] in self.local_names or (model["tag"] + ":latest") in self.local_names
        if local:
            self.btn_pull.configure(state="disabled", text="已安装", **gray)
        elif self.running or not self.ollama_state.get("running"):
            self.btn_pull.configure(state="disabled", text="拉取模型", **gray)
        else:
            self.btn_pull.configure(state="normal", text="拉取模型", **soft)

    def _on_pull_click(self):
        model = self._current_model()
        if not model or self.running:
            return
        if not self._ensure_ollama_or_wizard():
            return
        self.running = True
        self.cancel_evt.clear()
        self._refresh_controls()
        self.var_stage.set(f"正在下载模型 {model['tag']} …")
        self.bar.set(0)
        self.lbl_pct.configure(text="0%")
        self._pull_log_mark = -1
        self._pull_status = ""
        self._log(f"开始拉取模型 {model['tag']}（约 {model['weights_mb'] / 1024:.1f} GB）")
        threading.Thread(target=self._pull_worker, args=(model["tag"],), daemon=True).start()

    def _pull_worker(self, tag):
        from .core import ollama
        client = ollama.Client()
        try:
            def on_progress(obj):
                if self.cancel_evt.is_set():
                    raise CancelledError()
                self.q.put(("pull_progress", obj))
            client.pull(tag, on_progress=on_progress, timeout=7200)
            self._record_pulled_manifest(client, tag)
            self.q.put(("pull_done", tag))
        except CancelledError:
            self.q.put(("pull_cancelled", None))
        except Exception as exc:
            self.q.put(("pull_error", str(exc)))

    def _record_pulled_manifest(self, client, tag):
        """拉取成功后记录实际体积/摘要/量化，供预算校准与镜像漂移检测使用。"""
        try:
            items = client.list_models(timeout=10)
        except Exception:
            return
        wanted = {tag, tag + ":latest", tag[:-7] if tag.endswith(":latest") else tag}
        for item in items:
            names = {item.get("name"), item.get("model")} - {None, ""}
            if not (names & wanted):
                continue
            name = item.get("name") or item.get("model") or tag
            details = item.get("details") or {}
            try:
                reg, info, drift = calibration.record(
                    name, item.get("size") or 0, item.get("digest") or "",
                    details.get("quantization_level") or "", registry=self.calibrated,
                )
            except Exception:
                return
            self.calibrated = reg
            if drift:
                self.q.put(("log", f"[警告] {drift}"))
            if info:
                quant = f" · 量化 {info['quantization']}" if info.get("quantization") else ""
                self.q.put(("log", f"已记录模型实际体积：{info['size_mb']} MB{quant}（用于显存预算校准）"))
            return

    def _handle_pull_progress(self, obj):
        total = obj.get("total") or 0
        completed = obj.get("completed") or 0
        status_text = obj.get("status") or ""
        if total > 0:
            pct = min(100, int(completed * 100 / total))
            self.bar.set(pct)
            self.lbl_pct.configure(text=f"{pct}%")
            self.var_stage.set(f"正在下载模型… {completed / 1048576:.0f} / {total / 1048576:.0f} MB")
            if pct >= self._pull_log_mark + 20:
                self._pull_log_mark = pct - pct % 20
                self._log(f"模型下载 {pct}%（{completed / 1048576:.0f} MB / {total / 1048576:.0f} MB）")
        elif status_text and status_text != self._pull_status:
            self._pull_status = status_text
            self.var_stage.set(f"模型处理中：{status_text}")
            self._log(f"模型：{status_text}")

    # ------------------------------------------------------------------ #
    # 生成字幕 / 字幕合并进视频
    # ------------------------------------------------------------------ #
    def _update_embed_button(self):
        ready = (
            not self.running
            and bool(self.video_path)
            and os.path.isfile(self.video_path or "")
            and len(self.outputs) >= 2
            and all(p and os.path.isfile(p) for p in self.outputs[:2])
        )
        if ready:
            self.btn_embed.configure(state="normal", bg=OK_BG, fg=OK)
        else:
            self.btn_embed.configure(state="disabled", bg="#f1f5f9", fg="#94a3b8")

    def _on_embed(self):
        """把两个 SRT 作为可切换的软字幕轨直接写入原视频（不生成副本视频）。"""
        if self.running:
            return
        if not self.video_path or not os.path.isfile(self.video_path):
            messagebox.showwarning("还没有视频", "请先选择一个视频文件。")
            return
        if len(self.outputs) < 2 or not all(p and os.path.isfile(p) for p in self.outputs[:2]):
            messagebox.showwarning("还没有字幕", "请先点击「生成字幕」，完成后再点「字幕写入视频」。")
            return
        main_path, orig_path = self.outputs[0], self.outputs[1]
        try:
            from .core import embed
            tracks = embed.subtitle_tracks(
                main_path, orig_path,
                bilingual=bool((self._last_job or {}).get("bilingual", True)),
                source_lang=(self._last_job or {}).get("source_lang"),
            )
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("无法写入", f"读取字幕文件失败：{exc}")
            return
        if not tracks:
            messagebox.showerror("无法写入", "字幕文件内容为空或无法解析，请重新生成字幕后重试。")
            return
        src = os.path.abspath(self.video_path)
        final = embed.final_video_path(src)
        same = os.path.normcase(final) == os.path.normcase(src)
        if same:
            question = (
                "将把字幕直接写入原视频并替换原文件（不保留副本）：\n\n%s\n\n"
                "原视频会被覆盖，无法恢复，是否继续？" % src
            )
        else:
            question = (
                "将把字幕直接写入原视频（不保留副本）：\n\n%s\n\n写入后会删除原文件：\n%s\n\n是否继续？"
                % (final, src)
            )
        if not messagebox.askyesno("写入并替换原视频？", question):
            return
        self.running = True
        self.cancel_evt.clear()
        self.bar.set(0)
        self.lbl_pct.configure(text="0%")
        self.var_stage.set("正在把字幕写入视频…")
        self._refresh_controls()
        self._log(f"开始写入字幕：{src}")
        self._log("写入字幕轨：" + " / ".join(f"{title}（{len(cues)} 条）" for title, _lang, cues in tracks))
        self._log("音视频流直接复制，不重新编码；直接写入原视频，不生成副本文件")
        if not same:
            self._log(f"完成后原文件将变为：{final}（原文件删除）")
        threading.Thread(target=self._embed_worker, args=(src, tracks), daemon=True).start()

    def _embed_worker(self, video_path, tracks):
        try:
            from .core import embed

            def on_progress(frac):
                self.q.put(("embed_progress", frac))

            result = embed.merge_into_video(
                video_path, tracks, progress=on_progress, cancelled=self.cancel_evt.is_set,
            )
            self.q.put(("embed_done", {"path": result, "source": video_path}))
        except CancelledError:
            self.q.put(("cancelled", None))
        except EmbedError as exc:
            self.q.put(("embed_error", str(exc)))
        except Exception as exc:  # noqa: BLE001
            self.q.put(("embed_error", f"意外错误：{type(exc).__name__}: {exc}"))

    def _handle_embed_done(self, payload):
        if isinstance(payload, dict):
            path, src = payload.get("path"), payload.get("source")
        else:
            path, src = payload, None
        self._finish_task()
        self.bar.set(100)
        self.lbl_pct.configure(text="100%")
        self.var_stage.set("字幕已写入视频")
        self.out_dir = os.path.dirname(path) or self.out_dir
        self._set_open_enabled(True)
        if src and os.path.normcase(path) != os.path.normcase(os.path.abspath(src)):
            self.video_path = path
            self._draw_drop()
            self._log(f"原文件 {os.path.basename(src)} 已替换为 {os.path.basename(path)}（未保留副本）")
        self._log(f"字幕已写入视频：{path}")
        self._log("播放时在播放器的字幕菜单里可切换「中文（双语）/ 原文」或关闭字幕")
        self._update_embed_button()
        messagebox.showinfo(
            "写入完成",
            f"字幕已直接写入视频（未生成副本文件）：\n\n{path}\n\n"
            "原视频已被替换。\n"
            "PotPlayer / VLC / MPV 等播放时默认显示「中文（双语）」字幕，可在「字幕」菜单切换「原文」或关闭；\n"
            "Windows 11 自带「媒体播放器」若不自动显示，点播放器里的「字幕」按钮选择「中文（双语）」。",
        )

    def _set_open_enabled(self, enabled):
        if enabled:
            self.btn_open.configure(state="normal", bg=ACCENT_SOFT, fg=ACCENT)
        else:
            self.btn_open.configure(state="disabled", bg="#f1f5f9", fg="#94a3b8")

    def _on_go(self):
        if self.running:
            return
        model = self._current_model()
        if not model:
            messagebox.showwarning("没有可用模型", "没有推荐到可用模型，请检查显卡与显存是否满足要求。")
            return
        if not self.video_path or not os.path.isfile(self.video_path):
            messagebox.showwarning("还没有选择视频", "请先把电影文件拖入窗口，或点击虚线区域选择文件。")
            return
        if not (self.gpu_info and self.gpu_info.get("discrete")):
            messagebox.showerror("不支持", "未检测到独立显卡，本项目仅支持带独立显卡的 Windows PC。")
            return
        if not self._ensure_ollama_or_wizard():
            return

        stem = os.path.splitext(os.path.basename(self.video_path))[0]
        out_dir = os.path.dirname(os.path.abspath(self.video_path))
        main_path = os.path.join(out_dir, f"{stem}.zh.srt")
        orig_path = os.path.join(out_dir, f"{stem}.orig.srt")
        if os.path.exists(main_path) or os.path.exists(orig_path):
            if not messagebox.askyesno("覆盖已有字幕？", f"输出目录已存在同名字幕：\n{os.path.basename(main_path)}\n是否覆盖？"):
                return
        try:
            probe = os.path.join(out_dir, f".__write_test_{os.getpid()}")
            with open(probe, "w", encoding="utf-8") as fh:
                fh.write("ok")
            os.remove(probe)
        except OSError as exc:
            messagebox.showerror("输出目录不可写", f"无法写入视频所在目录：\n{out_dir}\n{exc}\n请把视频移到有写入权限的目录后重试。")
            return

        local = model["tag"] in self.local_names or (model["tag"] + ":latest") in self.local_names
        if not local:
            if not messagebox.askyesno(
                "需要下载模型",
                f"模型 {model['tag']} 尚未下载，约 {model['weights_mb'] / 1024:.1f} GB。\n"
                f"将先自动下载模型，再开始生成字幕，是否继续？",
            ):
                return

        job = {
            "video": self.video_path, "output_dir": out_dir, "stem": stem,
            "model": model["tag"], "num_ctx": model["ctx"], "uncensored": bool(model.get("uncensored")),
            "asr_model": ASR_MODELS.get(self.var_asr.get(), "auto"),
            "source_lang": SRC_LANGS.get(self.var_src.get()),
            "bilingual": bool(self.var_bilingual.get()),
            "gpu_tier": self.gpu_info.get("tier"),
            "discrete": True,
        }

        self.running = True
        self.cancel_evt.clear()
        self.outputs = []
        self._last_job = job
        self._set_open_enabled(False)
        self.bar.set(0)
        self.lbl_pct.configure(text="0%")
        self.var_stage.set("准备中…")
        self._refresh_controls()
        self._log("────────── 开始新任务 ──────────")
        self._log(f"视频：{self.video_path}")
        self._log(f"模型：{model['tag']}{'（无审查）' if model.get('uncensored') else ''} · 上下文 {model['ctx']} · "
                  f"源语言 {self.var_src.get()} · 识别模型 {self.var_asr.get()} · "
                  f"字幕 {'双语' if job['bilingual'] else '纯中文'}")
        threading.Thread(target=self._pipeline_worker, args=(job,), daemon=True).start()

    def _pipeline_worker(self, job):
        callbacks = _Callbacks(self.q, self.cancel_evt)
        try:
            from .core import pipeline
            result = pipeline.run_pipeline(job, callbacks)
            self.q.put(("done", result))
        except CancelledError:
            self.q.put(("cancelled", None))
        except PipelineError as exc:
            self.q.put(("error", str(exc)))
        except Exception as exc:  # 未预期错误也要回显，避免界面卡住
            self.q.put(("error", f"意外错误：{type(exc).__name__}: {exc}"))

    def _on_cancel(self):
        if not self.running:
            return
        self.cancel_evt.set()
        self.var_stage.set("正在取消…")
        self.btn_cancel.configure(state="disabled")
        self._log("已请求取消任务…")

    def _finish_task(self):
        self.running = False
        self._refresh_controls()

    def _handle_done(self, result):
        self._finish_task()
        self.outputs = [result.get("main"), result.get("orig")]
        self.out_dir = os.path.dirname(result.get("main") or "")
        self.bar.set(100)
        self.lbl_pct.configure(text="100%")
        self.var_stage.set(f"完成 · 共 {result.get('cues', 0)} 条字幕")
        self._set_open_enabled(True)
        self._update_embed_button()
        self._log(f"生成完成：{result.get('main')}")
        self._log(f"原文对照：{result.get('orig')}")
        if result.get("warnings"):
            self._log(f"[提示] 有 {result['warnings']} 条字幕未成功翻译，已保留原文")
        self._refresh_local_async()
        message = f"字幕已生成（{result.get('cues', 0)} 条）：\n\n{result.get('main')}\n\n原文对照：\n{result.get('orig')}"
        if result.get("warnings"):
            message += f"\n\n注意：有 {result['warnings']} 条翻译未成功，已保留原文。"
        messagebox.showinfo("生成完成", message)

    def _handle_error(self, message):
        self._finish_task()
        self.var_stage.set("生成失败")
        self._log(f"[错误] {message}")
        messagebox.showerror("生成失败", message)

    def _handle_cancelled(self):
        self._finish_task()
        self.var_stage.set("已取消")
        self._log("任务已取消")

    # ------------------------------------------------------------------ #
    # 工具
    # ------------------------------------------------------------------ #
    def _refresh_local_async(self):
        if os.environ.get("OLLAMA_SUBTITLE_MOCK") == "1":
            return

        def work():
            from .core import ollama
            try:
                names = ollama.Client().local_names(timeout=4)
            except Exception:
                names = set()
            self.q.put(("local_refresh", names))
        threading.Thread(target=work, daemon=True).start()

    def _refresh_download_label(self):
        try:
            root = storage.data_root()
        except Exception:
            root = ""
        self.var_dl.set(f"下载至：{_short_path(root, 24)}" if root else "")

    def _on_change_download_dir(self):
        """选择新的下载位置（Ollama 模型 / 语音识别权重 / Ollama 安装包）。"""
        if self.running or getattr(self, "_starting_ollama", False):
            return
        from .core import ollama, settings

        current = storage.data_root()
        initial = current if os.path.isdir(current) else os.path.dirname(current)
        chosen = filedialog.askdirectory(
            parent=self.root,
            title="选择下载位置（模型 / 语音识别权重 / Ollama 安装包）",
            initialdir=initial or os.path.expanduser("~"),
            mustexist=False,
        )
        if not chosen:
            return
        chosen = os.path.abspath(chosen)
        if os.path.normcase(chosen) == os.path.normcase(current):
            return
        ok, err = storage.is_writable_dir(chosen)
        if not ok:
            messagebox.showerror("目录不可写", f"无法写入所选目录：\n{chosen}\n{err}\n\n请换一个有写入权限的目录。")
            return
        try:
            free_gb = shutil.disk_usage(chosen).free / (1024 ** 3)
        except OSError:
            free_gb = 0.0
        if free_gb and free_gb < 10:
            if not messagebox.askyesno(
                "磁盘空间较少",
                f"所选位置可用空间仅 {free_gb:.1f} GB。\n"
                "模型通常需要 5–10 GB，语音识别权重约 1.5–3 GB，Ollama 约 2 GB。\n是否仍使用该位置？",
            ):
                return
        try:
            settings.set_data_dir(chosen)
        except OSError as exc:
            messagebox.showerror("保存失败", f"无法保存下载位置设置：\n{exc}")
            return
        self._refresh_download_label()
        self._log(f"下载位置已更改为：{chosen}")
        self._log("模型（Ollama）、语音识别权重与 Ollama 安装包将保存到新位置；已下载的旧文件不会自动迁移。")

        portable = ollama.is_portable_cli(self.ollama_state.get("cli"))
        if self.ollama_state.get("running") and not portable:
            self._log("[提示] 当前使用的是系统安装的 Ollama 服务，其模型目录由 Ollama 自身管理，不会随本设置改变；"
                      "语音识别权重与 Ollama 安装包已使用新位置。")
            self.root.after(50, self._start_analysis)
            return
        if self.ollama_state.get("running") and portable:
            self._log("正在重启便携版 Ollama 服务，让新的模型目录生效…")
            self._restart_ollama_for_dir()
            return
        self.root.after(50, self._start_analysis)

    def _restart_ollama_for_dir(self):
        if getattr(self, "_starting_ollama", False):
            return
        self._starting_ollama = True
        self._refresh_controls()
        self.var_stage.set("正在重启 Ollama 服务以应用新的模型目录…")

        def work():
            from .core import ollama
            try:
                ver = ollama.restart_portable(timeout=40)
                self.q.put(("ollama_restart_blocked", None) if ver is None else ("ollama_ready", ver))
            except Exception as exc:
                self.q.put(("ollama_start_error", str(exc)))

        threading.Thread(target=work, daemon=True).start()

    def _open_output(self):
        target = self.out_dir or (os.path.dirname(self.video_path) if self.video_path else "")
        if not target or not os.path.isdir(target):
            return
        try:
            if sys.platform == "win32":
                os.startfile(target)  # type: ignore[attr-defined]
            else:
                subprocess.Popen(["xdg-open", target])
        except Exception as exc:
            messagebox.showinfo("输出文件夹", f"请手动打开：\n{target}\n（{exc}）")

    def _on_close(self):
        if self.running:
            if not messagebox.askokcancel("正在生成字幕", "任务仍在运行，确定要退出吗？"):
                return
            self.cancel_evt.set()
        try:
            if self._wizard is not None and self._wizard.winfo_exists():
                self._wizard.cancel_evt.set()
        except Exception:
            pass
        self.root.destroy()

    # ------------------------------------------------------------------ #
    # 事件循环
    # ------------------------------------------------------------------ #
    def _poll(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "analysis":
                    self._handle_analysis(payload)
                elif kind == "log":
                    self._log(payload)
                elif kind == "stage":
                    self.var_stage.set(payload)
                elif kind == "progress":
                    pct = max(0.0, min(100.0, float(payload)))
                    self.bar.set(pct)
                    self.lbl_pct.configure(text=f"{int(pct)}%")
                elif kind == "done":
                    self._handle_done(payload)
                elif kind == "error":
                    self._handle_error(payload)
                elif kind == "cancelled":
                    self._handle_cancelled()
                elif kind == "embed_progress":
                    pct = max(0.0, min(100.0, float(payload) * 100.0))
                    self.bar.set(pct)
                    self.lbl_pct.configure(text=f"{int(pct)}%")
                    self.var_stage.set(f"正在把字幕写入视频… {int(pct)}%")
                elif kind == "embed_done":
                    self._handle_embed_done(payload)
                elif kind == "embed_error":
                    self._finish_task()
                    self.var_stage.set("字幕写入失败")
                    self._log(f"[错误] 字幕写入失败：{payload}")
                    messagebox.showerror("字幕写入失败", str(payload))
                elif kind == "pull_progress":
                    self._handle_pull_progress(payload)
                elif kind == "pull_done":
                    self.running = False
                    self._refresh_controls()
                    self.bar.set(100)
                    self.lbl_pct.configure(text="100%")
                    self.var_stage.set(f"模型 {payload} 下载完成，可以开始生成字幕")
                    self._log(f"模型 {payload} 下载完成")
                    keep = self._current_model() or {}
                    self.calibrated = calibration.load()
                    self._populate_models(keep_base_tag=keep.get("base_tag") or keep.get("tag"))
                    self._refresh_local_async()
                    self._update_model_state()
                elif kind == "pull_cancelled":
                    self.running = False
                    self._refresh_controls()
                    self.var_stage.set("模型下载已取消")
                    self._log("模型下载已取消")
                elif kind == "pull_error":
                    self.running = False
                    self._refresh_controls()
                    self.var_stage.set("模型下载失败")
                    self._log(f"[错误] 模型下载失败：{payload}")
                    messagebox.showerror("模型下载失败", str(payload))
                elif kind == "local_refresh":
                    self.local_names = payload or set()
                    self._update_model_state()
                elif kind == "ollama_ready":
                    self._starting_ollama = False
                    self._log(f"Ollama 服务已启动{(' · ' + payload) if payload else ''}")
                    self.var_stage.set("Ollama 服务已就绪")
                    self._start_analysis()
                elif kind == "ollama_start_error":
                    self._starting_ollama = False
                    self._log(f"[错误] 启动 Ollama 服务失败：{payload}")
                    messagebox.showerror("启动 Ollama 失败", str(payload))
                    self._refresh_controls()
                    self._update_ollama_bar()
                elif kind == "ollama_restart_blocked":
                    self._starting_ollama = False
                    self._log("[提示] 无法自动重启 Ollama 服务（端口仍被占用）：请退出正在运行的 Ollama 后点「重新检测」或重开软件，"
                              "新模型目录将在下次启动时生效。")
                    self.var_stage.set("下载位置已保存；请退出 Ollama 后重开软件使模型目录生效")
                    self._refresh_controls()
                    messagebox.showinfo(
                        "请重启 Ollama",
                        "下载位置已保存，但无法自动重启当前占用端口的 Ollama 服务。\n\n"
                        "请退出正在运行的 Ollama（含系统托盘图标），然后点「重新检测」或重开本软件；\n"
                        "新的模型目录会在下次启动 Ollama 时生效。\n"
                        "语音识别权重与 Ollama 安装包已立即使用新位置。",
                    )
                    self._start_analysis()
        except queue.Empty:
            pass
        except Exception as exc:  # UI 更新异常不拖垮事件循环
            try:
                self._log(f"[界面异常] {type(exc).__name__}: {exc}")
            except Exception:
                pass
        self.root.after(100, self._poll)


class OllamaInstallDialog(tk.Toplevel):
    """Ollama 启用向导：一键下载官方 Windows 便携包 → 解压到 runtime → 启动服务。"""

    def __init__(self, parent, on_done, log_cb=None):
        super().__init__(parent)
        self.parent = parent
        self.on_done = on_done
        self.log_cb = log_cb
        self.q = queue.Queue()
        self.cancel_evt = threading.Event()
        self.busy = False
        self.finished = False
        self._last_pct_log = -20.0

        self.title("一键安装 Ollama")
        self.configure(bg=CARD)
        self.resizable(False, False)
        self.transient(parent)
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self._place_over_parent()
        self.after(120, self._poll)

    def _build(self):
        outer = tk.Frame(self, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        outer.pack(fill="both", expand=True)
        box = tk.Frame(outer, bg=CARD)
        box.pack(fill="both", expand=True, padx=22, pady=18)

        tk.Label(box, text="启用本地 Ollama（翻译字幕需要）", bg=CARD, fg=FG,
                 font=self._font(13, True)).pack(anchor="w")
        from .core import ollama as _ollama, storage as _storage
        try:
            dl_root = _storage.data_root()
            exe_dir = _ollama._portable_exe() and os.path.dirname(_ollama._portable_exe()) or os.path.join(dl_root, "tools", "ollama")
            models_dir = _ollama.portable_models_dir()
        except Exception:
            exe_dir, models_dir = r"runtime\tools\ollama", r"runtime\models\ollama"
        tk.Label(
            box, bg=CARD, fg=MUTED, font=self._font(9), justify="left", anchor="w", wraplength=540,
            text=f"程序会从 Ollama 官方源下载 Windows 版压缩包（当前约 1.8 GB），解压到 {_short_path(exe_dir, 52)}，"
                 "随后校验并启动本地服务。\n\n"
                 "· 不需要管理员权限，不写系统目录、不改注册表\n"
                 f"· 模型文件保存在 {_short_path(models_dir, 52)}，随下载位置一起管理\n"
                 "· 下载支持断点续传；中断后再次点击「一键安装」会继续\n"
                 "· 无法访问官方源时：先自行下载 ollama-windows-amd64.zip，再点下方「选择本地安装包…」",
        ).pack(anchor="w", pady=(8, 12))

        row = tk.Frame(box, bg=CARD)
        row.pack(fill="x")
        self.var_stage = tk.StringVar(value="点击「一键安装」开始")
        tk.Label(row, textvariable=self.var_stage, bg=CARD, fg=FG, font=self._font(9),
                 anchor="w", justify="left", wraplength=440).pack(side="left", fill="x", expand=True)
        self.lbl_pct = tk.Label(row, text="0%", bg=CARD, fg=MUTED, font=self._font(9))
        self.lbl_pct.pack(side="right")

        self.bar = ProgressBar(box, height=8)
        self.bar.pack(fill="x", pady=(8, 8))

        log_wrap = tk.Frame(box, bg="#f8fafc", highlightbackground=BORDER, highlightthickness=1)
        log_wrap.pack(fill="x")
        self.txt_log = tk.Text(log_wrap, height=4, bg="#f8fafc", fg=MUTED, relief="flat", bd=0,
                               font=("Consolas", 8), wrap="word", padx=8, pady=6, state="disabled",
                               highlightthickness=0)
        self.txt_log.pack(fill="x")

        btns = tk.Frame(box, bg=CARD)
        btns.pack(fill="x", pady=(14, 0))
        self.btn_cancel = tk.Button(
            btns, text="关闭", command=self._on_close, bg="#f1f5f9", fg=FG,
            activebackground="#e2e8f0", activeforeground=FG, relief="flat",
            font=self._font(10), padx=14, pady=7, cursor="hand2",
        )
        self.btn_cancel.pack(side="right")
        self.btn_install = tk.Button(
            btns, text="一键安装（约 1.8 GB）", command=lambda: self._start_install(None),
            bg=ACCENT, fg="#ffffff", activebackground=ACCENT_D, activeforeground="#ffffff",
            disabledforeground="#e0e7ff", relief="flat", font=self._font(10, True),
            padx=18, pady=8, cursor="hand2",
        )
        self.btn_install.pack(side="right", padx=(0, 10))
        self.btn_zip = tk.Button(
            btns, text="选择本地安装包…", command=self._choose_zip, bg=ACCENT_SOFT, fg=ACCENT,
            activebackground="#e0e7ff", activeforeground=ACCENT, relief="flat",
            font=self._font(9), padx=12, pady=8, cursor="hand2",
        )
        self.btn_zip.pack(side="left")

    @staticmethod
    def _font(size=10, bold=False):
        try:
            fam = tkfont.nametofont("TkDefaultFont").actual("family") or "TkDefaultFont"
        except Exception:
            fam = "TkDefaultFont"
        return (fam, size, "bold" if bold else "normal")

    def _place_over_parent(self):
        self.update_idletasks()
        try:
            width = max(self.winfo_reqwidth(), 600)
            height = self.winfo_reqheight()
            px, py = self.parent.winfo_rootx(), self.parent.winfo_rooty()
            pw, ph = self.parent.winfo_width(), self.parent.winfo_height()
            x = px + max(0, (pw - width) // 2)
            y = py + max(0, (ph - height) // 3)
            self.geometry(f"+{x}+{y}")
        except Exception:
            pass

    def _append_log(self, text):
        stamp = time.strftime("%H:%M:%S")
        try:
            self.txt_log.configure(state="normal")
            self.txt_log.insert("end", f"[{stamp}] {text}\n")
            self.txt_log.see("end")
            self.txt_log.configure(state="disabled")
        except tk.TclError:
            pass

    def _set_busy(self, busy):
        self.busy = busy
        if busy:
            self.btn_install.configure(state="disabled", text="正在安装…")
            self.btn_zip.configure(state="disabled")
            self.btn_cancel.configure(text="取消", command=self._cancel, state="normal")
        else:
            self.btn_install.configure(state="disabled" if self.finished else "normal")
            if not self.finished:
                self.btn_install.configure(text="一键安装（约 1.8 GB）")
            self.btn_zip.configure(state="normal")
            self.btn_cancel.configure(text="关闭", command=self._on_close, state="normal")

    def _choose_zip(self):
        if self.busy:
            return
        path = filedialog.askopenfilename(
            parent=self, title="选择 Ollama Windows 安装包（.zip）",
            filetypes=[("Ollama 压缩包", "*.zip"), ("所有文件", "*.*")],
        )
        if path:
            self._start_install(path)

    def _start_install(self, local_zip):
        if self.busy:
            return
        self.finished = False
        self.cancel_evt = threading.Event()
        self._last_pct_log = -20.0
        self._set_busy(True)
        self.bar.set(0)
        self.lbl_pct.configure(text="0%")
        if local_zip:
            self.var_stage.set("正在解压本地安装包…")
            self._append_log(f"使用本地安装包：{os.path.basename(local_zip)}")
        else:
            self.var_stage.set("正在连接 Ollama 官方下载源…")
            self._append_log("开始从官方源下载 Ollama（约 1.8 GB，可断点续传）")
        threading.Thread(target=self._worker, args=(local_zip,), daemon=True).start()

    def _worker(self, local_zip):
        from .core import ollama, ollama_setup
        cancel_evt = self.cancel_evt

        def cb(event):
            self.q.put(("progress", event))

        try:
            if local_zip:
                result = ollama_setup.install_from_zip(local_zip, cb, cancel_evt)
            else:
                result = ollama_setup.install(cb, cancel_evt)
            self.q.put(("stage", "正在启动 Ollama 服务…"))
            version = ollama.ensure_service(timeout=45)
            result["version"] = version or result.get("version", "")
            self.q.put(("done", result))
        except CancelledError:
            self.q.put(("cancelled", None))
        except Exception as exc:
            self.q.put(("error", str(exc)))

    def _handle_progress(self, ev):
        phase = ev.get("phase")
        pct = float(ev.get("pct") or 0.0)
        done_mb = float(ev.get("done_mb") or 0.0)
        total_mb = float(ev.get("total_mb") or 0.0)
        if phase == "download":
            self.bar.set(pct)
            self.lbl_pct.configure(text=f"{int(pct)}%")
            if total_mb:
                self.var_stage.set(f"正在下载 Ollama… {pct:.0f}%（{done_mb:.0f} / {total_mb:.0f} MB）")
            else:
                self.var_stage.set(f"正在下载 Ollama… 已下载 {done_mb:.0f} MB")
            if pct >= self._last_pct_log + 20:
                self._last_pct_log = pct - pct % 20
                self._append_log(f"已下载 {pct:.0f}%（{done_mb / 1024:.2f} GB）")
        elif phase == "extract":
            if total_mb:
                self.bar.set(pct)
                self.lbl_pct.configure(text=f"{int(pct)}%")
                self.var_stage.set(f"正在解压安装包… {pct:.0f}%（{done_mb:.0f} / {total_mb:.0f} MB）")
            else:
                self.var_stage.set("正在解压安装包…")
        elif phase == "verify":
            self.bar.set(99)
            self.lbl_pct.configure(text="99%")
            self.var_stage.set("正在校验 ollama.exe（--version）…")

    def _handle_done(self, result):
        self.finished = True
        self.busy = False
        self.bar.set(100)
        self.lbl_pct.configure(text="100%")
        version = (result or {}).get("version") or ""
        self.var_stage.set(f"✓ 安装完成{(' · ' + version) if version else ''}，Ollama 服务已启动")
        self._append_log(f"安装位置：{result.get('exe')}")
        self._append_log("Ollama 已就绪，可以开始生成字幕。")
        self._set_busy(False)
        self.btn_install.configure(state="disabled", text="✓ 已完成")
        if self.log_cb:
            try:
                self.log_cb(f"Ollama 一键安装完成：{result.get('exe')} {version}".strip())
            except Exception:
                pass
        if self.on_done:
            try:
                self.on_done(result)
            except Exception:
                pass
        self.after(1200, self._auto_close)

    def _auto_close(self):
        try:
            self.destroy()
        except tk.TclError:
            pass

    def _handle_cancelled(self):
        self.busy = False
        self.bar.set(0)
        self.lbl_pct.configure(text="0%")
        self.var_stage.set("已取消（已下载部分会保留，下次可继续）")
        self._append_log("已取消安装")
        self._set_busy(False)

    def _handle_error(self, message):
        self.busy = False
        self.var_stage.set("安装失败")
        self._append_log(f"[失败] {message}")
        self._set_busy(False)
        if not self.finished:
            self.btn_install.configure(text="重试安装")
        self.after(10, lambda: messagebox.showerror(
            "Ollama 安装失败",
            f"{message}\n\n可点击「重试安装」，或点击「选择本地安装包…」"
            "选择已下载的 ollama-windows-amd64.zip。",
            parent=self,
        ))

    def _cancel(self):
        if not self.busy:
            return
        self.cancel_evt.set()
        self.var_stage.set("正在取消…")
        self.btn_cancel.configure(state="disabled")

    def _on_close(self):
        if self.busy:
            if not messagebox.askokcancel("正在安装", "安装仍在进行，确定要取消并关闭吗？", parent=self):
                return
            self.cancel_evt.set()
        try:
            self.destroy()
        except tk.TclError:
            pass

    def _poll(self):
        try:
            if not self.winfo_exists():
                return
        except tk.TclError:
            return
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "progress":
                    self._handle_progress(payload)
                elif kind == "stage":
                    self.var_stage.set(payload)
                    self._append_log(payload)
                elif kind == "done":
                    self._handle_done(payload)
                elif kind == "cancelled":
                    self._handle_cancelled()
                elif kind == "error":
                    self._handle_error(payload)
        except queue.Empty:
            pass
        except Exception as exc:
            self._append_log(f"[界面异常] {type(exc).__name__}: {exc}")
        try:
            self.after(100, self._poll)
        except tk.TclError:
            pass


def launch():
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    SubtitleApp(root)
    root.mainloop()
