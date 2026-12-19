"""运行时目录：优先 exe 同级 runtime/，不可写时退到 %LOCALAPPDATA%\\SubtitleTranslate。"""

import os
import sys
import tempfile


def app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    # app/core/storage.py -> app -> 项目根
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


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
        try:
            os.makedirs(cand, exist_ok=True)
            probe = os.path.join(cand, ".write_test")
            with open(probe, "w", encoding="utf-8") as fh:
                fh.write("ok")
            os.remove(probe)
            return cand
        except OSError:
            continue
    fallback = os.path.join(tempfile.gettempdir(), "SubtitleTranslate")
    os.makedirs(fallback, exist_ok=True)
    return fallback


def ensure_subdir(*parts):
    path = os.path.join(runtime_root(), *parts)
    os.makedirs(path, exist_ok=True)
    return path
