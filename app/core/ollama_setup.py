"""Ollama 一键安装：下载官方 Windows 便携包 → 解压到 <下载位置>\\tools\\ollama → 验证。

只做三件事，不写系统目录、不改注册表、不申请管理员权限：
  1. 下载官方 `ollama-windows-amd64.zip` 到 <下载位置>\\downloads（支持断点续传）
  2. 解压到 <下载位置>\\tools\\ollama（防 zip-slip；自动抹平压缩包内的嵌套目录）
  3. 运行 `ollama.exe --version` 验证；成功后由调用方启动服务并设为私有模型目录

下载位置默认为 runtime 目录，可在界面「更改下载位置…」中更改（storage.data_root()）。
"""

import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import zipfile

from . import storage
from .errors import CancelledError, OllamaError

CHUNK = 256 * 1024
ZIP_NAME = "ollama-windows-amd64.zip"
USER_AGENT = "SubtitleTranslate/0.2 (+local desktop)"

# 官方源：ollama.com 会 302 到 GitHub Release 的最新资产
DEFAULT_URLS = (
    "https://ollama.com/download/ollama-windows-amd64.zip",
    "https://github.com/ollama/ollama/releases/latest/download/ollama-windows-amd64.zip",
)

# 下载走系统代理设置（与企业/校园网代理兼容）
_NET_OPENER = urllib.request.build_opener()


class OllamaSetupError(OllamaError):
    """一键安装过程中的可展示错误。"""


def install_dir():
    return os.path.join(storage.data_root(), "tools", "ollama")


def downloads_dir():
    return storage.ensure_data_subdir("downloads")


def installed_exe():
    path = os.path.join(install_dir(), "ollama.exe")
    return path if os.path.isfile(path) else None


def download_urls():
    custom = (os.environ.get("OLLAMA_SUBTITLE_OLLAMA_URL") or "").strip()
    return ([custom] if custom else []) + list(DEFAULT_URLS)


def _emit(cb, event):
    if cb:
        try:
            cb(event)
        except Exception:
            pass


def _free_mb(path):
    try:
        return shutil.disk_usage(path).free / 1048576.0
    except OSError:
        return 0.0


# --------------------------------------------------------------------------- #
# 下载
# --------------------------------------------------------------------------- #
def _download(url, dest, progress_cb=None, cancel_evt=None, timeout=90):
    """下载到 dest（先写 .part，支持 Range 续传；服务器不支持范围请求则重试一次从头下）。"""
    part = dest + ".part"
    last_err = ""
    for attempt in range(3):
        existing = os.path.getsize(part) if os.path.exists(part) else 0
        headers = {"User-Agent": USER_AGENT}
        if existing > 0:
            headers["Range"] = f"bytes={existing}-"
        req = urllib.request.Request(url, headers=headers)
        try:
            resp = _NET_OPENER.open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            # 416/501：服务端不接受此范围或客户端范围请求，删掉残留重来
            if existing > 0 and exc.code in (416, 501, 400):
                try:
                    os.remove(part)
                except OSError:
                    pass
                last_err = f"HTTP {exc.code}"
                continue
            raise OllamaSetupError(f"下载失败（HTTP {exc.code}），请检查网络或使用「选择本地安装包」") from None
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            last_err = str(exc)
            if attempt < 2:
                continue
            raise OllamaSetupError(f"无法连接下载源：{exc}。可稍后重试，或使用「选择本地安装包」") from None

        with resp:
            status = getattr(resp, "status", 200) or 200
            if existing > 0 and status == 206:
                mode, done = "ab", existing
            else:
                mode, done = "wb", 0
            length = resp.headers.get("Content-Length")
            try:
                total = done + int(length) if length and str(length).isdigit() else 0
            except ValueError:
                total = 0
            if mode == "wb":
                try:
                    if os.path.exists(part):
                        os.remove(part)
                except OSError:
                    pass
            wrote = 0
            try:
                with open(part, mode) as fh:
                    while True:
                        if cancel_evt is not None and cancel_evt.is_set():
                            raise CancelledError()
                        chunk = resp.read(CHUNK)
                        if not chunk:
                            break
                        fh.write(chunk)
                        wrote += len(chunk)
                        done += len(chunk)
                        _emit(progress_cb, {
                            "phase": "download",
                            "done_mb": done / 1048576.0,
                            "total_mb": total / 1048576.0,
                            "pct": min(99.0, done * 100.0 / total) if total else 0.0,
                        })
            except (OSError, TimeoutError) as exc:
                last_err = str(exc)
                if attempt < 2:
                    continue
                raise OllamaSetupError(f"下载中断：{exc}。已下载部分已保留，可重试续传") from None
            if total and os.path.getsize(part) != total:
                last_err = f"文件大小不符（{os.path.getsize(part)} / {total}）"
                continue
            os.replace(part, dest)
            return dest
    raise OllamaSetupError(f"下载失败：{last_err or '未知原因'}")


# --------------------------------------------------------------------------- #
# 解压
# --------------------------------------------------------------------------- #
def _safe_name(raw):
    name = str(raw).replace("\\", "/")
    parts = [p for p in name.split("/") if p not in ("", ".")]
    if not parts or ".." in parts or ":" in parts[0] or name.startswith("/"):
        raise OllamaSetupError("安装包内含有非法路径，已拒绝解压")
    return parts


def extract_zip(zip_path, dest=None, progress_cb=None, cancel_evt=None):
    """解压到 dest（默认 <下载位置>\\tools\\ollama），返回 ollama.exe 的绝对路径。"""
    if not zipfile.is_zipfile(zip_path):
        raise OllamaSetupError("所选文件不是有效的 zip 压缩包")
    dest = os.path.abspath(dest or install_dir())
    parent = os.path.dirname(dest)
    os.makedirs(parent, exist_ok=True)
    tmp = dest + ".extracting"
    if os.path.exists(tmp):
        shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)

    with zipfile.ZipFile(zip_path) as zf:
        infos = [i for i in zf.infolist() if not i.is_dir()]
        total = sum(max(0, i.file_size) for i in infos)
        need_mb = total / 1048576.0
        free_mb = _free_mb(parent)
        if free_mb and free_mb < need_mb + 256:
            shutil.rmtree(tmp, ignore_errors=True)
            raise OllamaSetupError(
                f"磁盘空间不足：解压需要约 {need_mb / 1024:.1f} GB，当前可用 {free_mb / 1024:.1f} GB")
        done = 0
        for info in infos:
            if cancel_evt is not None and cancel_evt.is_set():
                shutil.rmtree(tmp, ignore_errors=True)
                raise CancelledError()
            parts = _safe_name(info.filename)
            target = os.path.join(tmp, *parts)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as out:
                while True:
                    if cancel_evt is not None and cancel_evt.is_set():
                        shutil.rmtree(tmp, ignore_errors=True)
                        raise CancelledError()
                    buf = src.read(CHUNK)
                    if not buf:
                        break
                    out.write(buf)
                    done += len(buf)
                    if total:
                        _emit(progress_cb, {
                            "phase": "extract",
                            "done_mb": done / 1048576.0,
                            "total_mb": need_mb,
                            "pct": min(99.0, done * 100.0 / total),
                        })

    # 抹平压缩包内可能存在的顶层目录
    found = None
    for root, _dirs, files in os.walk(tmp):
        if "ollama.exe" in [f.lower() for f in files]:
            found = root
            break
    if not found:
        shutil.rmtree(tmp, ignore_errors=True)
        raise OllamaSetupError("安装包内未找到 ollama.exe，可能不是 Ollama Windows 版压缩包")

    if os.path.exists(dest):
        shutil.rmtree(dest, ignore_errors=True)
    if os.path.abspath(found) == os.path.abspath(tmp):
        os.replace(tmp, dest)
    else:
        os.replace(found, dest)
        shutil.rmtree(tmp, ignore_errors=True)
    exe = os.path.join(dest, "ollama.exe")
    if not os.path.isfile(exe):
        raise OllamaSetupError("解压完成但未找到 ollama.exe")
    return exe


# --------------------------------------------------------------------------- #
# 验证与安装入口
# --------------------------------------------------------------------------- #
def verify_exe(exe=None, timeout=30):
    """运行 `ollama.exe --version` 验证可执行；返回版本文本。"""
    exe = exe or installed_exe()
    if not exe or not os.path.isfile(exe):
        raise OllamaSetupError("未找到 ollama.exe")
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    try:
        proc = subprocess.run(
            [exe, "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=timeout, creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise OllamaSetupError(f"校验 ollama.exe 失败：{exc}") from None
    text = (proc.stdout or b"").decode("utf-8", "replace").strip()
    if proc.returncode != 0 or not text:
        raise OllamaSetupError(f"ollama.exe 校验失败（退出码 {proc.returncode}）")
    first = text.splitlines()[0].strip()
    return first[:120]


def install_from_zip(zip_path, progress_cb=None, cancel_evt=None, verify=True):
    """从本地 zip 安装。返回 {exe, version, source}。"""
    _emit(progress_cb, {"phase": "extract", "pct": 0.0, "done_mb": 0.0, "total_mb": 0.0})
    exe = extract_zip(zip_path, None, progress_cb, cancel_evt)
    if verify:
        _emit(progress_cb, {"phase": "verify", "pct": 100.0})
        version = verify_exe(exe)
    else:
        version = ""
    return {"exe": exe, "version": version, "source": "local_zip"}


def install(progress_cb=None, cancel_evt=None):
    """一键安装：依次尝试下载源 → 解压 → 验证；成功返回 {exe, version, source}。"""
    root = storage.data_root()
    dl_dir = downloads_dir()
    zip_path = os.path.join(dl_dir, ZIP_NAME)
    downloaded_from = ""

    # 上次已下载但安装失败时，直接复用本地 zip，避免重新下载 1.8 GB
    if os.path.isfile(zip_path) and not zipfile.is_zipfile(zip_path):
        try:
            os.remove(zip_path)
        except OSError:
            pass
    if os.path.isfile(zip_path) and zipfile.is_zipfile(zip_path):
        downloaded_from = "reuse"
    else:
        free_mb = _free_mb(root)
        if free_mb and free_mb < 3072:
            raise OllamaSetupError(
                f"磁盘空间不足：安装 Ollama 至少需要 3 GB 可用空间，当前仅 {free_mb / 1024:.1f} GB")
        last_err = ""
        for url in download_urls():
            try:
                _download(url, zip_path, progress_cb, cancel_evt)
                downloaded_from = url
                break
            except CancelledError:
                raise
            except OllamaSetupError as exc:
                last_err = str(exc)
                continue
        if not downloaded_from:
            raise OllamaSetupError(last_err or "所有下载源均不可用")

    _emit(progress_cb, {"phase": "verify", "pct": 99.0})
    try:
        result = install_from_zip(zip_path, progress_cb, cancel_evt, verify=True)
    except CancelledError:
        raise
    result["source"] = downloaded_from
    # 安装包约 1.8GB，验证成功后清理；失败时保留 zip 便于复用？不算失败：zip 可重装
    try:
        os.remove(zip_path)
    except OSError:
        pass
    return result
