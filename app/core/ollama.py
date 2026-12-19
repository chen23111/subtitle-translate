"""Ollama HTTP 客户端与服务拉起（桌面版直接使用用户本机的 Ollama）。"""

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

from .errors import OllamaError

DEFAULT_BASE = "http://127.0.0.1:11434"
# 本地回环不走系统代理
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _error_text(exc):
    try:
        body = exc.read().decode("utf-8", "replace")
        try:
            return json.loads(body).get("error") or body[:300]
        except Exception:
            return body[:300]
    except Exception:
        return str(exc)


class Client:
    def __init__(self, base=None):
        self.base = (base or os.environ.get("OLLAMA_HOST_URL") or DEFAULT_BASE).rstrip("/")

    def _open(self, path, payload=None, timeout=15, method=None):
        data = None
        headers = {}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            self.base + path, data=data, headers=headers,
            method=method or ("POST" if data is not None else "GET"),
        )
        try:
            return _OPENER.open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            raise OllamaError(f"Ollama 返回 {exc.code}：{_error_text(exc)}") from None
        except (urllib.error.URLError, OSError) as exc:
            raise OllamaError(f"无法连接 Ollama 服务（{exc}）") from None

    # ---- 基础接口 ----
    def version(self, timeout=3):
        with self._open("/api/version", timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8")).get("version", "")

    def list_models(self, timeout=8):
        with self._open("/api/tags", timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data.get("models", []) or []

    def local_names(self, timeout=8):
        names = set()
        for item in self.list_models(timeout=timeout):
            for key in ("name", "model"):
                val = item.get(key)
                if val:
                    names.add(val)
                    if not val.endswith(":latest"):
                        names.add(val + ":latest")
        return names

    def ps(self, timeout=5):
        with self._open("/api/ps", timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data.get("models", []) or []

    def unload(self, model, timeout=90):
        """请求卸载模型（keep_alive=0）。失败不抛错，由调用方决定是否记录。"""
        try:
            with self._open("/api/generate", {"model": model, "keep_alive": 0}, timeout=timeout) as resp:
                resp.read()
            return True
        except OllamaError:
            return False

    def pull(self, model, on_progress=None, timeout=7200):
        """拉取模型（流式 NDJSON），on_progress(dict) 收到 {status,total,completed}。"""
        req = urllib.request.Request(
            self.base + "/api/pull",
            data=json.dumps({"model": model, "stream": True}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        try:
            resp = _OPENER.open(req, timeout=timeout)
        except urllib.error.HTTPError as exc:
            raise OllamaError(f"拉取模型失败（{exc.code}）：{_error_text(exc)}") from None
        except (urllib.error.URLError, OSError) as exc:
            raise OllamaError(f"拉取模型失败，无法连接 Ollama：{exc}") from None
        with resp:
            for raw in resp:
                line = raw.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line.decode("utf-8", "replace"))
                except Exception:
                    continue
                if isinstance(obj, dict) and obj.get("error"):
                    raise OllamaError(f"拉取模型失败：{obj['error']}")
                if on_progress and isinstance(obj, dict):
                    try:
                        on_progress(obj)
                    except Exception:
                        pass

    def chat(self, model, messages, options=None, keep_alive="10m", think_false=False,
             fmt=None, timeout=300):
        payload = {
            "model": model, "messages": messages, "stream": False,
            "keep_alive": keep_alive, "options": options or {},
        }
        if think_false:
            payload["think"] = False
        if fmt is not None:
            payload["format"] = fmt
        with self._open("/api/chat", payload, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", "replace"))
        if isinstance(data, dict) and data.get("error"):
            raise OllamaError(f"Ollama 错误：{data['error']}")
        return ((data.get("message") or {}).get("content") or "").strip()


# --------------------------------------------------------------------------- #
# 服务查找与启动
# --------------------------------------------------------------------------- #
_spawned = None


def _portable_exe():
    """一键安装的便携 Ollama：<下载位置>\\tools\\ollama\\ollama.exe（兼容旧 runtime 位置）。"""
    try:
        from . import storage
        roots = [storage.data_root()]
        base = storage.runtime_root()
        if os.path.normcase(base) != os.path.normcase(roots[0]):
            roots.append(base)
        for root in roots:
            path = os.path.join(root, "tools", "ollama", "ollama.exe")
            if os.path.isfile(path):
                return path
    except Exception:
        pass
    return None


def portable_models_dir():
    """便携版 Ollama 的模型目录 <下载位置>\\models\\ollama。"""
    from . import storage
    return os.path.join(storage.data_root(), "models", "ollama")


def is_portable_cli(cli=None):
    """cli 是否指向本程序便携安装的 Ollama（位于 tools\\ollama 下）。"""
    cli = cli or find_cli()
    if not cli:
        return False
    try:
        from . import storage
        exe = os.path.normcase(os.path.abspath(cli))
        roots = {os.path.abspath(storage.data_root()), os.path.abspath(storage.runtime_root())}
        for root in roots:
            base = os.path.normcase(os.path.join(root, "tools", "ollama"))
            if exe.startswith(base + os.sep):
                return True
    except Exception:
        pass
    return False


def find_cli():
    portable = _portable_exe()
    if portable:
        return portable
    cand = []
    w = shutil.which("ollama")
    if w:
        cand.append(w)
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "")
        if local:
            cand.append(os.path.join(local, "Programs", "Ollama", "ollama.exe"))
        cand.append(r"C:\Program Files\Ollama\ollama.exe")
        if getattr(sys, "frozen", False):
            cand.append(os.path.join(os.path.dirname(sys.executable), "tools", "ollama", "ollama.exe"))
    for path in cand:
        if path and os.path.isfile(path):
            return path
    return None


def status(timeout=3):
    client = Client()
    try:
        return {"running": True, "version": client.version(timeout=timeout), "error": "",
                "cli": find_cli()}
    except OllamaError as exc:
        return {"running": False, "version": "", "error": str(exc), "cli": find_cli()}


def _spawn_env(exe):
    """便携版：把模型目录固定到 <下载位置>\\models\\ollama，保证卸载程序即清理干净。"""
    try:
        from . import storage
        if not is_portable_cli(exe):
            return None
        models_dir = os.path.join(storage.data_root(), "models", "ollama")
        os.makedirs(models_dir, exist_ok=True)
        env = os.environ.copy()
        env["OLLAMA_MODELS"] = models_dir
        env.setdefault("OLLAMA_HOST", "127.0.0.1:11434")
        return env
    except Exception:
        return None


def stop_spawned(timeout=5):
    """停止由本进程启动的 Ollama 服务子进程；返回是否确实停止了一个进程。"""
    global _spawned
    proc, _spawned = _spawned, None
    if proc is None or proc.poll() is not None:
        return False
    try:
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
    except Exception:
        pass
    return True


def _kill_portable_processes(portable_exe):
    """Windows：仅结束由便携目录 ollama.exe 启动的 ollama 进程（切换模型目录时重启用）。"""
    if sys.platform != "win32":
        return
    target = os.path.normcase(os.path.abspath(portable_exe))
    script = (
        "$p = Get-CimInstance Win32_Process -Filter \"Name='ollama.exe'\" | "
        "Where-Object { $_.ExecutablePath -and ($_.ExecutablePath.ToLower() -eq $env:OST_PORTABLE_EXE) }; "
        "foreach ($x in $p) { Stop-Process -Id $x.ProcessId -Force -ErrorAction SilentlyContinue }"
    )
    env = os.environ.copy()
    env["OST_PORTABLE_EXE"] = target
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", script], env=env,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=15, creationflags=0x08000000)
    except Exception:
        pass


def _wait_offline(seconds):
    """等待 Ollama 端口离线；离线返回 True。"""
    deadline = time.time() + max(0.0, seconds)
    while True:
        try:
            Client().version(timeout=1)
        except Exception:
            return True
        if time.time() >= deadline:
            return False
        time.sleep(0.4)


def restart_portable(timeout=40):
    """重启便携 Ollama 服务，使新的模型目录（OLLAMA_MODELS）生效。

    成功返回版本号；若端口仍被其他 Ollama 服务占用（例如系统安装版，无法由本程序重启），
    返回 None，由调用方提示用户。
    """
    cli = find_cli()
    stop_spawned()
    if not _wait_offline(2.5) and is_portable_cli(cli):
        _kill_portable_processes(cli)
        _wait_offline(8.0)
    if not _wait_offline(0.1):
        return None  # 端口仍被占用：不是本程序能重启的便携实例
    return ensure_service(timeout=timeout)


def ensure_service(client=None, timeout=30):
    """确保 Ollama 服务可用：未运行则尝试用本机 or 便携 ollama.exe 拉起 serve。返回版本号。"""
    global _spawned
    client = client or Client()
    try:
        return client.version(timeout=3)
    except OllamaError:
        pass
    exe = find_cli()
    if not exe:
        raise OllamaError("未检测到 Ollama，请使用界面上的「一键安装 Ollama」完成安装")
    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    try:
        _spawned = subprocess.Popen(
            [exe, "serve"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=flags, env=_spawn_env(exe),
        )
    except OSError as exc:
        raise OllamaError(f"启动 Ollama 服务失败：{exc}") from None
    deadline = time.time() + timeout
    last_err = ""
    while time.time() < deadline:
        try:
            return client.version(timeout=2)
        except OllamaError as exc:
            last_err = str(exc)
            time.sleep(0.6)
    raise OllamaError(f"Ollama 服务启动超时：{last_err}")
