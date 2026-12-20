"""本地启动器源码：由 install_windows.py 用 PyInstaller 打包成 `Subtitle Translate.exe`。

打包后的 exe 放在项目根目录，只做一件事：用项目 `.venv` 里的 `pythonw.exe`
启动 `app/main.py`（无控制台窗口）。
"""

import os
import subprocess
import sys


def main():
    base = os.path.dirname(os.path.abspath(sys.executable))
    pythonw = os.path.join(base, ".venv", "Scripts", "pythonw.exe")
    entry = os.path.join(base, "app", "main.py")
    if not os.path.isfile(pythonw) or not os.path.isfile(entry):
        return 1
    subprocess.Popen([pythonw, entry], cwd=base, close_fds=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
