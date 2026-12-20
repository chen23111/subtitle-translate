"""语音识别子进程入口。

由主进程以隐藏参数 `--asr-worker <job.json>` 启动：独立进程加载 faster-whisper，
识别结束后进程退出，显存自然归还，再交给 Ollama 做翻译（避免 ASR 与翻译同时占用显存）。
"""

import json
import os
import time
import traceback


def _write_json(path, payload):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False)
    os.replace(tmp, path)


def _patch_pyav_open():
    """兼容 PyAV >= 19：它的 av.open() 去掉了 metadata_errors 参数，而 faster-whisper
    1.2.x 解码音频时仍会传 metadata_errors="ignore"。这里做一层包装，遇到不支持时去掉该参数再调用。"""
    try:
        import av
        orig = av.open
        if getattr(orig, "_subtitle_translate_compat", False):
            return

        def _compat_open(*args, **kwargs):
            try:
                return orig(*args, **kwargs)
            except TypeError as exc:
                if "metadata_errors" in kwargs and "metadata_errors" in str(exc):
                    kwargs = dict(kwargs)
                    kwargs.pop("metadata_errors", None)
                    return orig(*args, **kwargs)
                raise

        _compat_open._subtitle_translate_compat = True
        av.open = _compat_open
    except Exception:
        pass


def run_worker(job_path):
    try:
        with open(job_path, "r", encoding="utf-8") as fh:
            job = json.load(fh)
    except Exception:
        return 2
    out_path = job.get("out") or (job_path + ".out.json")
    progress_path = job.get("progress")
    device = job.get("device", "cpu")
    compute_type = job.get("compute_type", "int8")

    _patch_pyav_open()
    try:
        from faster_whisper import WhisperModel
    except Exception as exc:
        _write_json(out_path, {"ok": False, "error": f"缺少语音识别组件 faster-whisper：{exc}"})
        return 1

    try:
        model_kwargs = {"device": device, "compute_type": compute_type}
        if job.get("model_dir"):
            model_kwargs["download_root"] = job["model_dir"]
        model = WhisperModel(job["model"], **model_kwargs)

        transcribe_kwargs = {
            "language": job.get("language") or None,
            "vad_filter": True,
            "condition_on_previous_text": False,
            "beam_size": 5,
        }
        if job.get("initial_prompt"):
            transcribe_kwargs["initial_prompt"] = job["initial_prompt"]

        segments, info = model.transcribe(job["audio"], **transcribe_kwargs)
        duration = float(getattr(info, "duration", 0.0) or 0.0)
        language = getattr(info, "language", "") or ""
        probability = float(getattr(info, "language_probability", 0.0) or 0.0)

        if progress_path:
            _write_json(progress_path, {"done": 0, "end": 0.0, "duration": duration})

        items = []
        last_emit = 0.0
        for index, segment in enumerate(segments):
            text = (segment.text or "").strip()
            if text:
                items.append({"start": float(segment.start), "end": float(segment.end), "text": text})
            now = time.time()
            if progress_path and (index == 0 or now - last_emit > 0.4):
                last_emit = now
                _write_json(progress_path, {
                    "done": len(items), "end": float(segment.end), "duration": duration,
                })

        _write_json(out_path, {
            "ok": True, "language": language, "language_probability": probability,
            "duration": duration, "segments": items, "device": device,
            "compute_type": compute_type, "model": job.get("model"),
        })
        return 0
    except Exception as exc:
        _write_json(out_path, {
            "ok": False, "error": f"{type(exc).__name__}: {exc}",
            "trace": traceback.format_exc()[-4000:], "device": device,
        })
        return 1
