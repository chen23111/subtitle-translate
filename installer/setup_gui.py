"""Subtitle Translate · Windows 安装程序（Setup）。

由 PyInstaller 打包为单文件 `subtitle-translate-v1.2.2-win64-setup.exe`：
  pyinstaller --onefile --windowed --name "subtitle-translate-v1.0.3-win64-setup" \
      --icon docs/app.ico --add-data "app.zip;." installer/setup_gui.py

功能：
  1. 让用户选择安装目录（默认 D:\\SubtitleTranslate；没有 D 盘或不可写时默认
     C:\\Users\\<用户名>\\Apps\\SubtitleTranslate），也可浏览选择 C / D 盘其他目录；
  2. 把内置的 app.zip（便携版程序文件）释放到所选目录；若同时内置了 cuda.zip
     （cuBLAS 12 运行库，构建时由 installer/fetch_cuda_libs.py 准备），一并释放到
     <安装目录>\\runtime\\tools\\cuda\\bin，供 faster-whisper 的 CUDA 语音识别使用；
  3. 在桌面创建 `Subtitle Translate.lnk` 快捷方式（并在开始菜单创建同名快捷方式）；
     桌面上只留这一个快捷方式，程序文件夹不会放到桌面；
  4. 安装完成后可直接启动程序。

构建时把 cuda.zip 一起打进安装程序（见 scripts/build_setup.py）：
  --add-data "app.zip;." --add-data "cuda.zip;."

静默/自动化参数（用于测试或批量部署）：
  --silent --dir <安装目录> [--desktop-dir <快捷方式目录>] [--no-shortcut]
  [--no-startmenu] [--no-launch] [--payload <app.zip 路径>] [--cuda-payload <cuda.zip 路径>]
"""

import argparse
import os
import shutil
import subprocess
import sys
import threading
import zipfile
from pathlib import Path

APP_NAME = "Subtitle Translate"
APP_VERSION = "1.2.2"
EXE_NAME = "SubtitleTranslate.exe"


def resource_path(rel_name):
    """PyInstaller onefile 解包目录（sys._MEIPASS）或脚本所在目录。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / rel_name
    return Path(__file__).resolve().parent / rel_name


def desktop_dir():
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "Desktop")
            return Path(os.path.expandvars(value))
    except Exception:
        return Path.home() / "Desktop"


def start_menu_dir():
    appdata = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
    return Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs"


def is_writable_dir(path):
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def default_install_dir():
    """优先 D:\\SubtitleTranslate；没有可写的 D 盘时用用户目录下的 Apps 目录（C 盘）。"""
    d_drive = Path("D:/")
    if d_drive.exists() and is_writable_dir(d_drive):
        return Path(r"D:\SubtitleTranslate")
    return Path.home() / "Apps" / APP_NAME.replace(" ", "")


def create_shortcut(lnk_path, target_exe, work_dir, description, icon_file=None):
    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    if lnk_path.exists():
        lnk_path.unlink()
    try:
        import pylnk3

        pylnk3.for_file(
            str(target_exe),
            lnk_name=str(lnk_path),
            description=description,
            icon_file=str(icon_file or target_exe),
            work_dir=str(work_dir),
        )
        return True
    except Exception:
        pass
    # 后备方案：用 PowerShell 的 WScript.Shell 创建 .lnk
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        "$l = $ws.CreateShortcut('%s'); $l.TargetPath = '%s'; $l.WorkingDirectory = '%s'; "
        "$l.IconLocation = '%s,0'; $l.Description = '%s'; $l.Save()"
        % (lnk_path, target_exe, work_dir, icon_file or target_exe, description)
    )
    return subprocess.call(["powershell", "-NoProfile", "-Command", ps]) == 0


def _resolve_cuda_payload(cuda_payload=None):
    """找到随安装包内置的 cuda.zip（cuBLAS 12 运行库）；没有则返回 None。"""
    candidates = []
    if cuda_payload:
        candidates.append(Path(cuda_payload))
    candidates.append(resource_path("cuda.zip"))
    for path in candidates:
        if path and path.is_file():
            return path
    return None


def _extract_cuda_libs(cuda_zip, target, progress=None):
    """把 cuda.zip 里的 DLL 平铺释放到 <安装目录>\\runtime\\tools\\cuda\\bin。

    runtime\\ 在覆盖升级时不会清空，因此已有模型 / 配置不受影响；同名 DLL 直接覆盖。
    """
    cuda_dir = Path(target) / "runtime" / "tools" / "cuda" / "bin"
    with zipfile.ZipFile(cuda_zip) as zf:
        infos = [
            i for i in zf.infolist()
            if not i.is_dir() and "__MACOSX" not in i.filename and i.filename.lower().endswith(".dll")
        ]
        total = sum(i.file_size for i in infos) or 1
        cuda_dir.mkdir(parents=True, exist_ok=True)
        done = 0
        for info in infos:
            name = os.path.basename(info.filename.replace("\\", "/"))
            dest = cuda_dir / name
            with zf.open(info) as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            done += info.file_size
            if progress:
                progress(min(1.0, done / total))
    return cuda_dir


def install(payload_zip, target_dir, make_shortcut=True, make_startmenu=True,
            custom_desktop_dir=None, progress=None, cuda_payload=None, cuda_progress=None):
    target = Path(target_dir).expanduser().resolve()
    if not is_writable_dir(target):
        raise PermissionError(
            "无法写入目录：%s\n请换一个可写目录（如 D:\\SubtitleTranslate 或 C 盘用户目录下的文件夹）。" % target
        )

    internal = target / "_internal"
    if internal.exists():
        # 覆盖升级时先清掉旧版本的运行库目录，避免新旧 DLL 混在一起；runtime 数据保持不动
        shutil.rmtree(internal, ignore_errors=True)

    with zipfile.ZipFile(payload_zip) as zf:
        members = zf.infolist()
        total = len(members)
        for i, info in enumerate(members, 1):
            zf.extract(info, target)
            if progress and (i % 20 == 0 or i == total):
                progress(i, total)

    # 内置的 cuBLAS 12 运行库（可选）：释放到 runtime\tools\cuda\bin，供 CUDA 语音识别加载
    cuda_zip = _resolve_cuda_payload(cuda_payload)
    if cuda_zip is not None:
        _extract_cuda_libs(cuda_zip, target, progress=cuda_progress)

    exe = target / EXE_NAME
    desc = "%s v%s - 本地电影字幕工作台" % (APP_NAME, APP_VERSION)
    swapped = custom_desktop_dir is not None
    ddir = Path(custom_desktop_dir) if swapped else desktop_dir()
    if make_shortcut:
        create_shortcut(ddir / (APP_NAME + ".lnk"), exe, target, desc, exe)
    if make_startmenu:
        create_shortcut(start_menu_dir() / (APP_NAME + ".lnk"), exe, target, desc, exe)
    return target, exe


# --------------------------------------------------------------------------- #
# GUI
# --------------------------------------------------------------------------- #
def run_gui(preset_dir=None, payload=None, custom_desktop_dir=None, cuda_payload=None):
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title("%s v%s 安装程序" % (APP_NAME, APP_VERSION))
    root.geometry("760x540")
    root.resizable(False, False)
    root.attributes("-topmost", True)

    BG = "#f5f7fb"
    CARD = "#ffffff"
    ACCENT = "#4f46e5"
    FG = "#111827"
    MUTED = "#6b7280"
    root.configure(bg=BG)

    payload_path = Path(payload) if payload else resource_path("app.zip")
    initial = Path(preset_dir) if preset_dir else default_install_dir()

    tk.Label(root, text="安装 %s v%s" % (APP_NAME, APP_VERSION), bg=BG, fg=FG,
             font=("Microsoft YaHei UI", 16, "bold")).pack(anchor="w", padx=24, pady=(22, 4))
    tk.Label(root, text="本地电影字幕工作台 · 程序文件会安装到所选目录，桌面只创建一个快捷方式",
             bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 9), wraplength=680, justify="left").pack(anchor="w", padx=24)

    card = tk.Frame(root, bg=CARD, highlightbackground="#e5e7eb", highlightthickness=1)
    card.pack(fill="x", padx=24, pady=18)

    tk.Label(card, text="安装位置（可放在 C 盘或 D 盘，程序文件夹不会放到桌面）",
             bg=CARD, fg=FG, font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w", padx=16, pady=(14, 8))

    row = tk.Frame(card, bg=CARD)
    row.pack(fill="x", padx=16, pady=(0, 10))
    var_path = tk.StringVar(value=str(initial))
    ent = tk.Entry(row, textvariable=var_path, font=("Consolas", 10), relief="solid", bd=1)
    ent.pack(side="left", fill="x", expand=True, ipady=4)

    def browse():
        chosen = filedialog.askdirectory(initialdir=str(Path(var_path.get() or initial).parent), title="选择安装目录")
        if chosen:
            selected = Path(chosen)
            if selected.name.lower() != APP_NAME.replace(" ", "").lower() and selected.name.lower() != "subtitletranslate":
                selected = selected / "SubtitleTranslate"
            var_path.set(str(selected))
            low = str(selected).lower()
            if low == r"c:\subtitletranslate":
                var_drive.set("C")
            elif low == r"d:\subtitletranslate":
                var_drive.set("D")
            else:
                var_drive.set("custom")

    tk.Button(row, text="浏览…", command=browse, bg="#f3f4f6", fg=FG, relief="flat", padx=12, pady=4).pack(side="left", padx=(8, 0))

    quick = tk.Frame(card, bg=CARD)
    quick.pack(fill="x", padx=16, pady=(0, 12))
    init_text = str(initial)
    if init_text.lower().startswith("d:"):
        init_drive = "D"
    elif init_text.lower().startswith("c:") and "\\users\\" in init_text.lower():
        init_drive = "C"
    else:
        init_drive = "custom"
    var_drive = tk.StringVar(value=init_drive)

    def use_drive(drive):
        var_drive.set(drive)
        var_path.set(drive + r":\SubtitleTranslate")

    tk.Label(quick, text="选择安装盘：", bg=CARD, fg=FG,
             font=("Microsoft YaHei UI", 9, "bold")).pack(side="left")
    tk.Radiobutton(quick, text="C 盘", value="C", variable=var_drive,
                   command=lambda: use_drive("C"), bg=CARD, fg=ACCENT, selectcolor=CARD,
                   activebackground=CARD, font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(6, 0))
    tk.Radiobutton(quick, text="D 盘", value="D", variable=var_drive,
                   command=lambda: use_drive("D"), bg=CARD, fg=ACCENT, selectcolor=CARD,
                   activebackground=CARD, font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(10, 0))
    tk.Radiobutton(quick, text="自定义目录", value="custom", variable=var_drive,
                   bg=CARD, fg=MUTED, selectcolor=CARD,
                   activebackground=CARD, font=("Microsoft YaHei UI", 9)).pack(side="left", padx=(10, 0))

    cuda_note = "（含 cuBLAS 12 GPU 加速库）" if _resolve_cuda_payload(cuda_payload) else ""
    tk.Label(card, text="安装后会：释放程序文件%s，并在桌面和开始菜单创建「%s」快捷方式" % (cuda_note, APP_NAME),
             bg=CARD, fg=MUTED, font=("Microsoft YaHei UI", 9), wraplength=620, justify="left").pack(anchor="w", padx=16, pady=(0, 14))

    status = tk.StringVar(value="准备就绪")
    tk.Label(root, textvariable=status, bg=BG, fg=MUTED, font=("Microsoft YaHei UI", 9)).pack(anchor="w", padx=24)
    bar = ttk.Progressbar(root, mode="determinate", maximum=100)
    bar.pack(fill="x", padx=24, pady=(6, 14))

    btns = tk.Frame(root, bg=BG)
    btns.pack(fill="x", padx=24)
    btn_install = tk.Button(btns, text="开始安装", bg=ACCENT, fg="white", activebackground="#4338ca",
                            activeforeground="white", relief="flat", font=("Microsoft YaHei UI", 10, "bold"),
                            padx=22, pady=7)
    btn_install.pack(side="right")
    tk.Button(btns, text="退出", command=root.destroy, bg="#e5e7eb", fg=FG,
              relief="flat", padx=18, pady=7).pack(side="right", padx=(0, 10))

    def set_progress(i, total):
        pct = int(i * 100 / max(1, total))
        bar["value"] = pct
        status.set("正在释放程序文件… %d%%" % pct)

    def set_cuda_progress(frac):
        pct = int(max(0.0, min(1.0, frac)) * 100)
        bar["value"] = pct
        status.set("正在释放 CUDA GPU 加速库（cuBLAS 12，约 750 MB）… %d%%" % pct)

    def worker(target_dir):
        try:
            target, exe = install(payload_path, target_dir, custom_desktop_dir=custom_desktop_dir,
                                  progress=lambda i, t: root.after(0, set_progress, i, t),
                                  cuda_payload=cuda_payload,
                                  cuda_progress=lambda f: root.after(0, set_cuda_progress, f))
        except Exception as exc:  # noqa: BLE001
            root.after(0, lambda: finish_error(str(exc)))
            return
        root.after(0, lambda: finish_ok(target, exe))

    def finish_error(msg):
        btn_install.configure(state="normal")
        status.set("安装失败")
        messagebox.showerror("安装失败", msg)

    def finish_ok(target, exe):
        bar["value"] = 100
        status.set("安装完成")
        if custom_desktop_dir is None:
            extra = "\n\n桌面已创建快捷方式「%s」，开始菜单也已添加。" % APP_NAME
        else:
            extra = ""
        answer = messagebox.askyesno(
            "安装完成",
            "安装完成！\n\n安装目录：%s\n%s\n\n现在启动 %s 吗？" % (target, extra, APP_NAME),
        )
        root.destroy()
        if answer:
            subprocess.Popen([str(exe)], cwd=str(target), close_fds=True)

    def on_install():
        target_text = var_path.get().strip().strip('"')
        if not target_text:
            messagebox.showwarning("提示", "请先选择安装目录。")
            return
        target = Path(target_text)
        if target.exists() and any(target.iterdir()):
            if not messagebox.askyesno("确认", "目录 %s 不是空的，继续安装会覆盖同名文件，是否继续？" % target):
                return
        btn_install.configure(state="disabled")
        bar["value"] = 0
        status.set("开始安装…")
        threading.Thread(target=worker, args=(target_text,), daemon=True).start()

    btn_install.configure(command=on_install)
    root.mainloop()


def run_silent(args):
    payload_path = Path(args.payload) if args.payload else resource_path("app.zip")
    target, exe = install(
        payload_path,
        args.dir,
        make_shortcut=not args.no_shortcut,
        make_startmenu=not args.no_startmenu,
        custom_desktop_dir=args.desktop_dir,
        cuda_payload=args.cuda_payload,
    )
    print("INSTALLED %s -> %s" % (target, exe))
    if not args.no_launch and not args.no_shortcut:
        subprocess.Popen([str(exe)], cwd=str(target), close_fds=True)
    return 0


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--silent", action="store_true")
    parser.add_argument("--dir", default=None)
    parser.add_argument("--desktop-dir", default=None)
    parser.add_argument("--payload", default=None)
    parser.add_argument("--cuda-payload", default=None)
    parser.add_argument("--no-shortcut", action="store_true")
    parser.add_argument("--no-startmenu", action="store_true")
    parser.add_argument("--no-launch", action="store_true")
    args, _unknown = parser.parse_known_args()
    if args.silent:
        if not args.dir:
            print("--silent requires --dir")
            return 2
        return run_silent(args)
    run_gui(preset_dir=args.dir, payload=args.payload, custom_desktop_dir=args.desktop_dir,
            cuda_payload=args.cuda_payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
