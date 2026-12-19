"""在桌面创建「Subtitle Translate.lnk」快捷方式。

一般由 install_windows.py 调用；也可以单独执行：
    .venv\\Scripts\\python.exe scripts\\create_shortcut.py --root .

优先指向项目根目录的 `Subtitle Translate.exe`（带内嵌图标）；若该 exe 不存在
或传入 --no-exe，则回退为直接指向 `.venv\\Scripts\\pythonw.exe app\\main.py`。
"""

import argparse
import os
import sys
from pathlib import Path


def desktop_dir():
    """读取当前用户的桌面路径（兼容被 OneDrive 重定向的桌面）。"""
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


def main():
    parser = argparse.ArgumentParser(description="创建 Subtitle Translate 桌面快捷方式")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent.parent),
                        help="项目根目录（默认自动取脚本所在项目的根目录）")
    parser.add_argument("--desktop-dir", default=None, help="快捷方式输出目录（默认当前用户桌面）")
    parser.add_argument("--name", default="Subtitle Translate", help="快捷方式名称")
    parser.add_argument("--no-exe", action="store_true",
                        help="不指向 Subtitle Translate.exe，直接指向 .venv 的 pythonw.exe")
    args = parser.parse_args()

    if os.name != "nt":
        print("桌面快捷方式仅支持 Windows。")
        return 1

    try:
        import pylnk3
    except ImportError:
        print("缺少 pylnk3，请先执行：.venv\\Scripts\\python.exe -m pip install pylnk3")
        return 1

    root = Path(args.root).resolve()
    exe = root / "Subtitle Translate.exe"
    icon = root / "docs" / "app.ico"
    pythonw = root / ".venv" / "Scripts" / "pythonw.exe"
    entry = root / "app" / "main.py"

    use_exe = exe.is_file() and not args.no_exe
    if use_exe:
        target, arguments = exe, None
        icon_file = exe
    else:
        if not pythonw.is_file() or not entry.is_file():
            print("未找到 .venv 或 app/main.py，请先运行 python scripts\\install_windows.py")
            return 1
        target, arguments = pythonw, '"%s"' % entry
        icon_file = icon if icon.is_file() else pythonw

    desktop = Path(args.desktop_dir).expanduser() if args.desktop_dir else desktop_dir()
    desktop.mkdir(parents=True, exist_ok=True)
    lnk_path = desktop / (args.name + ".lnk")
    if lnk_path.exists():
        lnk_path.unlink()

    pylnk3.for_file(
        str(target),
        lnk_name=str(lnk_path),
        arguments=arguments,
        description="Subtitle Translate v%s - 本地电影字幕工作台" % _read_version(root),
        icon_file=str(icon_file),
        work_dir=str(root),
    )
    print("快捷方式已创建：%s" % lnk_path)
    print("  目标：%s" % target)
    return 0


def _read_version(root):
    try:
        text = (root / "app" / "__init__.py").read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.strip().startswith("__version__"):
                return line.split("=", 1)[1].strip().strip("\"'")
    except Exception:
        pass
    return ""


if __name__ == "__main__":
    sys.exit(main())
