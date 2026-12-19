"""运行时目录与下载位置。

- runtime_root()：配置 / 日志 / 临时目录；优先程序（exe 或项目）同级 runtime/，
  不可写时退到 %LOCALAPPDATA%\\SubtitleTranslate。
- data_root()：下载与存储根目录（Ollama 模型、语音识别权重、Ollama 安装包与程序）；
  用户可在界面「更改下载位置…」里改到其他磁盘，未设置时与 runtime_root() 相同。
"""

import os
import sys
import tempfile


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    # app/core/storage.py -> app -> 项目根
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def is_writable_dir(path):
    """确认目录可创建且可写：返回 (ok, 错误信息)。"""
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".write_test")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        return True, ""
    except OSError as exc:
        return False, str(exc)


def runtime_root():
    override = os.environ.get("OLLAMA_SUBTITLE_ROOT")
    if override:
        os.makedirs(override, exist_ok=True)
        return override

    candidates = [os.path.join(app_dir(), "runtime")]
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidates.append(os.path.join(local, "SubtitleTranslate"))
    else:
        candidates.append(os.path.join(os.path.expanduser("~"), ".subtitle-translate"))

    for cand in candidates:
        ok, _err = is_writable_dir(cand)
        if ok:
            return cand
    fallback = os.path.join(tempfile.gettempdir(), "SubtitleTranslate")
    os.makedirs(fallback, exist_ok=True)
    return fallback


def data_root():
    """下载/存储根目录：用户在界面更改的位置；未设置或不可用时回退 runtime_root()。"""
    try:
        from . import settings
        override = settings.data_dir_setting()
    except Exception:
        override = ""
    if override:
        ok, _err = is_writable_dir(override)
        if ok:
            return os.path.abspath(override)
    return runtime_root()


def ensure_subdir(*parts):
    path = os.path.join(runtime_root(), *parts)
    os.makedirs(path, exist_ok=True)
    return path


def ensure_data_subdir(*parts):
    path = os.path.join(data_root(), *parts)
    os.makedirs(path, exist_ok=True)
    return path
