"""流水线编排：Ollama 服务 → 模型下载 → 释放显存 → ASR 子进程 → 翻译 → 写入 SRT。"""

import json
import os
import shutil
import subprocess
import sys
import time
import uuid

from . import ollama, srt, storage, translate
from .errors import CancelledError, OllamaError, PipelineError


def _project_root():
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _worker_cmd(job_path):
    if getattr(sys, "frozen", False):
        return [sys.executable, "--asr-worker", job_path]
    return [sys.executable, os.path.join(_project_root(), "app", "main.py"), "--asr-worker", job_path]


def _fmt_clock(seconds):
    seconds = int(max(0.0, seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def asr_model_dir():
    r"""语音识别权重（faster-whisper）下载目录：<下载位置>\models\asr。"""
    return os.path.join(storage.data_root(), "models", "asr")


def _resolve_asr_model(choice, device):
    if choice and choice != "auto":
        return choice
    return "large-v3" if device == "cuda" else "medium"


def _spawn_asr(job, cb, run_dir, root, model_name, device, compute_type):
    """启动 ASR 子进程，轮询进度文件，返回 worker 写出的结果 dict。"""
    job_path = os.path.join(run_dir, f"asr_job_{device}.json")
    out_path = os.path.join(run_dir, f"asr_out_{device}.json")
    progress_path = os.path.join(run_dir, f"asr_progress_{device}.json")
    payload = {
        "audio": job["video"], "model": model_name, "device": device, "compute_type": compute_type,
        "language": job.get("source_lang") or None,
        "model_dir": asr_model_dir(),
        "out": out_path, "progress": progress_path,
    }
    with open(job_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False)

    env = os.environ.copy()
    env["HF_HUB_DISABLE_TELEMETRY"] = "1"
    env.setdefault("PYTHONIOENCODING", "utf-8")
    # 若用户把 CUDA 运行时放在程序的 runtime\tools\cuda\bin，优先注入给子进程
    cuda_bin = os.path.join(root, "tools", "cuda", "bin")
    if os.path.isdir(cuda_bin):
        env["PATH"] = cuda_bin + os.pathsep + env.get("PATH", "")

    flags = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW
    try:
        proc = subprocess.Popen(
            _worker_cmd(job_path), env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags,
        )
    except OSError as exc:
        return {"ok": False, "error": f"无法启动语音识别子进程：{exc}"}

    last_stage = 0.0
    try:
        while True:
            if cb.cancelled():
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    proc.kill()
                raise CancelledError()
            rc = proc.poll()
            now = time.time()
            if os.path.exists(progress_path) and now - last_stage > 0.7:
                try:
                    with open(progress_path, "r", encoding="utf-8") as fh:
                        prog = json.load(fh)
                    duration = float(prog.get("duration") or 0.0)
                    end = float(prog.get("end") or 0.0)
                    done = int(prog.get("done") or 0)
                    if duration > 0:
                        ratio = min(1.0, max(0.0, end / duration))
                        cb.progress(10.0 + 35.0 * ratio)
                        cb.stage(f"语音识别中 · {_fmt_clock(end)} / {_fmt_clock(duration)} · {done} 条")
                    else:
                        cb.stage(f"语音识别中 · 已转写 {done} 条")
                    last_stage = now
                except Exception:
                    pass
            if rc is not None:
                break
            time.sleep(0.3)
    finally:
        if proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass

    if cb.cancelled():
        raise CancelledError()
    if os.path.exists(out_path):
        try:
            with open(out_path, "r", encoding="utf-8") as fh:
                return json.load(fh)
        except Exception:
            pass
    return {"ok": False, "error": f"语音识别进程异常退出（退出码 {proc.returncode}）"}


def _write_atomic(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8-sig", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def run_pipeline(job, cb):
    """执行一次完整任务。cb: .stage(text) .log(text) .progress(pct 0-100) .cancelled()->bool"""
    if not job.get("discrete"):
        raise PipelineError("未检测到独立显卡，本项目仅支持带独立显卡的 Windows PC")

    root = storage.runtime_root()
    run_dir = os.path.join(root, "temp", "run-" + uuid.uuid4().hex[:8])
    os.makedirs(run_dir, exist_ok=True)
    client = ollama.Client()
    model = job["model"]
    used_model = False
    try:
        # 1. Ollama 服务
        cb.stage("连接 Ollama 服务")
        try:
            version = ollama.ensure_service(client)
        except OllamaError as exc:
            raise PipelineError(str(exc)) from None
        cb.log(f"Ollama 服务已就绪（版本 {version or '未知'}）")

        # 2. 模型是否在本机，否则先拉取
        if model not in client.local_names():
            cb.stage(f"下载模型 {model}")
            cb.log(f"本机没有 {model}，开始下载（首次体积较大，请耐心等待）…")
            state = {"last_log": 0.0, "last_status": ""}

            def on_pull(obj):
                if cb.cancelled():
                    raise CancelledError()
                total = obj.get("total") or 0
                completed = obj.get("completed") or 0
                if total > 0:
                    cb.progress(10.0 * min(1.0, completed / total))
                now = time.time()
                status_text = obj.get("status") or ""
                if now - state["last_log"] > 2.5:
                    state["last_log"] = now
                    if total > 0:
                        cb.log(f"下载 {model}：{completed / 1048576:.0f} / {total / 1048576:.0f} MB（{completed * 100 // total}%）")
                    elif status_text and status_text != state["last_status"]:
                        state["last_status"] = status_text
                        cb.log(f"模型：{status_text}")

            try:
                client.pull(model, on_progress=on_pull)
            except OllamaError as exc:
                raise PipelineError(str(exc)) from None
            if model not in client.local_names():
                raise PipelineError(f"模型 {model} 下载完成但仍未出现在本机模型列表中")
            cb.log(f"模型 {model} 下载完成")
        cb.progress(10.0)

        # 3. 预卸载：确保显存让给 ASR
        cb.stage("释放显存")
        try:
            for item in client.ps():
                name = item.get("name") or item.get("model")
                if name:
                    client.unload(name)
                    cb.log(f"已卸载常驻模型 {name}，把显存让给语音识别")
        except OllamaError:
            pass

        # 4. 语音识别（子进程，退出即释放显存）
        cb.stage("语音识别")
        gpu_tier = job.get("gpu_tier")
        if gpu_tier == "T0":
            attempts = [("cuda", "float16"), ("cpu", "int8")]
        else:
            attempts = [("cpu", "int8")]
            if gpu_tier in ("T1", "T2"):
                cb.log("[降级] 当前显卡不是 NVIDIA，语音识别改用 CPU int8（速度会明显变慢）")
        choice = job.get("asr_model") or "auto"
        asr_result = None
        last_error = ""
        for index, (device, compute_type) in enumerate(attempts):
            asr_model = _resolve_asr_model(choice, device)
            label = "GPU CUDA float16" if device == "cuda" else "CPU int8"
            cb.log(f"加载语音模型 {asr_model}（{label}）… 首次使用会自动下载识别权重")
            result = _spawn_asr(job, cb, run_dir, root, asr_model, device, compute_type)
            if result.get("ok"):
                asr_result = result
                break
            last_error = result.get("error") or "未知错误"
            if device == "cuda" and index + 1 < len(attempts):
                cb.log(f"[降级] CUDA 语音识别不可用（{last_error[:140]}），改用 CPU int8，速度会明显变慢")
                continue
            raise PipelineError(f"语音识别失败：{last_error}")
        if asr_result is None:
            raise PipelineError(f"语音识别失败：{last_error}")

        segments = asr_result.get("segments") or []
        if not segments:
            raise PipelineError("没有识别到语音内容：视频可能没有音轨，或语言不在支持范围内")
        language = asr_result.get("language") or (job.get("source_lang") or "")
        probability = float(asr_result.get("language_probability") or 0.0)
        cb.log(f"语音识别完成：{len(segments)} 条字幕 · 语言 {translate.language_label(language)}（置信度 {probability:.0%}）")
        cb.progress(45.0)

        # 5. 翻译
        cues = srt.sanitize_segments(segments)
        ctx = int(job.get("num_ctx") or 4096)
        total = len(cues)
        cb.stage(f"翻译字幕（0 / {total} 条）")
        state = {"last": 0.0}

        def on_translate_progress(frac):
            cb.progress(45.0 + 55.0 * frac)
            now = time.time()
            if now - state["last"] > 0.5:
                state["last"] = now
                cb.stage(f"翻译字幕（{int(frac * total)} / {total} 条）")

        used_model = True
        try:
            warnings = translate.translate_all(
                client, model, cues, ctx, language, cb.log, cb.cancelled, on_translate_progress,
            )
        except OllamaError as exc:
            raise PipelineError(f"翻译失败：{exc}") from None
        if cb.cancelled():
            raise CancelledError()

        # 6. 写入字幕并校验
        cb.stage("写入字幕文件")
        output_dir, stem = job["output_dir"], job["stem"]
        main_path = os.path.join(output_dir, f"{stem}.zh.srt")
        orig_path = os.path.join(output_dir, f"{stem}.orig.srt")
        main_text = srt.build_srt(cues, bilingual=bool(job.get("bilingual", True)))
        orig_text = srt.build_srt(cues, source_only=True)
        problems = srt.validate_srt(main_text, total) + srt.validate_srt(orig_text, total)
        if problems:
            raise PipelineError("字幕结构校验失败：" + "；".join(problems[:3]))
        _write_atomic(main_path, main_text)
        _write_atomic(orig_path, orig_text)
        cb.progress(100.0)
        cb.stage("完成")
        return {
            "main": main_path, "orig": orig_path, "cues": total, "warnings": warnings,
            "language": language, "model": model,
        }
    finally:
        if used_model:
            try:
                client.unload(model)
            except Exception:
                pass
        shutil.rmtree(run_dir, ignore_errors=True)
