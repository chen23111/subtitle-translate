#!/usr/bin/env python3
"""Subtitle Translate · Windows 一键安装脚本。

在项目根目录执行：
    python scripts\\install_windows.py

它会：
  1. 用当前 Python 创建项目内的 `.venv` 虚拟环境；
  2. 安装 `requirements.txt` 中的依赖；
  3. 生成带图标的本地启动器 `Subtitle Translate.exe`（PyInstaller 单文件，仅本机使用）；
  4. 在桌面创建 `Subtitle Translate.lnk` 快捷方式（指向该 exe）。

可选参数：
    --mirror URL        pip 镜像源，例如 https://pypi.tuna.tsinghua.edu.cn/simple
    --no-exe            跳过启动器 exe 构建，快捷方式直接指向 .venv 的 pythonw.exe
    --no-shortcut       只装环境，不创建桌面快捷方式
    --desktop-dir DIR   把快捷方式放到指定目录（默认当前用户桌面）
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VENV = ROOT / ".venv"
MIN_PYTHON = (3, 11)


def venv_python():
    return VENV / "Scripts" / "python.exe"


def run(cmd, **kwargs):
    printable = " ".join(str(c) for c in cmd)
    print("> " + printable, flush=True)
    return subprocess.call([str(c) for c in cmd], **kwargs)


def main():
    parser = argparse.ArgumentParser(description="Subtitle Translate Windows 一键安装")
    parser.add_argument("--mirror", default=None, help="pip 镜像源 URL")
    parser.add_argument("--no-exe", action="store_true", help="不构建本地启动器 exe")
    parser.add_argument("--no-shortcut", action="store_true", help="不创建桌面快捷方式")
    parser.add_argument("--desktop-dir", default=None, help="快捷方式输出目录（默认桌面）")
    args = parser.parse_args()

    if os.name != "nt":
        print("此脚本仅适用于 Windows；其他系统请参考 README 手动安装。")
        return 1
    if sys.version_info < MIN_PYTHON:
        print("需要 Python %d.%d 或更高版本；当前为 %s" % (MIN_PYTHON + (sys.version.split()[0],)))
        return 1

    index = ["-i", args.mirror] if args.mirror else []

    print("[1/4] 创建虚拟环境 .venv ...")
    if not venv_python().is_file():
        code = run([sys.executable, "-m", "venv", str(VENV)])
        if code != 0:
            print("创建虚拟环境失败。")
            return code

    if run([str(venv_python()), "-c", "import tkinter"]) != 0:
        print("当前 Python 缺少 tkinter。请安装 python.org 官方 Windows 版 Python 3.11/3.12")
        print("（安装时保留默认的 tcl/tk and IDLE 选项），再重新运行本脚本。")
        return 1

    pip = [str(venv_python()), "-m", "pip"]
    print("[2/4] 安装依赖 ...")
    code = run(pip + ["install", "-r", str(ROOT / "requirements.txt")] + index)
    if code != 0:
        print("依赖安装失败，请检查网络后重试（大陆网络可加 --mirror 指定镜像源）。")
        return code
    if not args.no_shortcut:
        code = run(pip + ["install", "-q", "pylnk3"] + index)
        if code != 0:
            print("pylnk3 安装失败，无法创建快捷方式。")
            return code

    exe_ok = False
    if not args.no_exe:
        print("[3/4] 生成带图标的本地启动器 Subtitle Translate.exe ...")
        try:
            code = run(pip + ["install", "-q", "pyinstaller"] + index)
            if code != 0:
                raise RuntimeError("pyinstaller 安装失败")
            with tempfile.TemporaryDirectory(prefix="subtitle-translate-build-") as tmp:
                tmp_path = Path(tmp)
                code = run([
                    str(venv_python()), "-m", "PyInstaller",
                    "--noconfirm", "--clean", "--onefile", "--windowed",
                    "--name", "Subtitle Translate",
                    "--icon", str(ROOT / "docs" / "app.ico"),
                    "--distpath", str(tmp_path / "dist"),
                    "--workpath", str(tmp_path / "build"),
                    "--specpath", str(tmp_path),
                    str(ROOT / "scripts" / "launcher.py"),
                ])
                built = tmp_path / "dist" / "Subtitle Translate.exe"
                if code != 0 or not built.is_file():
                    raise RuntimeError("PyInstaller 构建失败")
                shutil.copy2(built, ROOT / "Subtitle Translate.exe")
                exe_ok = True
        except Exception as exc:  # noqa: BLE001
            print("启动器生成失败，将回退为直接指向 pythonw.exe：%s" % exc)
    else:
        print("[3/4] 已跳过启动器 exe 生成（--no-exe）")

    if args.no_shortcut:
        print("[4/4] 已跳过创建桌面快捷方式（--no-shortcut）")
    else:
        print("[4/4] 创建桌面快捷方式 ...")
        cmd = [str(venv_python()), str(ROOT / "scripts" / "create_shortcut.py"), "--root", str(ROOT)]
        if args.desktop_dir:
            cmd += ["--desktop-dir", args.desktop_dir]
        if not exe_ok:
            cmd += ["--no-exe"]
        code = run(cmd)
        if code != 0:
            return code

    print("")
    print("安装完成！")
    print("  安装目录：%s" % ROOT)
    print("  启动方式：双击桌面的「Subtitle Translate」快捷方式，或运行：")
    print("            .venv\\Scripts\\python.exe app\\main.py")
    print("  首次使用：按向导安装 Ollama（约 1.8 GB）；首次生成字幕会下载语音识别权重。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
