"""已拉取模型的真实体积记录：显存预算校准与镜像漂移检测。

每次拉取成功后从 Ollama /api/tags 读取 size / digest / 量化级别，写入
<runtime>/config/pulled_models.json。后续估算时用实测体积替换内置估算值，
并在同一 tag 体积明显变化（例如社区镜像换了默认量化）时提示用户。
"""

import json
import os
import time

from . import storage

FILE_NAME = "pulled_models.json"
DRIFT_THRESHOLD = 0.10  # 体积变化超过 10% 视为上游权重/量化可能发生变化


def path():
    return os.path.join(storage.runtime_root(), "config", FILE_NAME)


def load():
    """读取记录；文件缺失或损坏时返回空字典，不影响主流程。"""
    try:
        with open(path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and isinstance(data.get("models"), dict):
            return data["models"]
    except Exception:
        pass
    return {}


def save(models):
    target = path()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"version": 1, "models": models}, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, target)


def _keys(tag):
    """Ollama 的名称归一化：无 tag 的模型实际带 :latest。"""
    tag = (tag or "").strip()
    if not tag:
        return []
    keys = [tag]
    if tag.endswith(":latest"):
        keys.append(tag[:-len(":latest")])
    elif ":" not in tag.rsplit("/", 1)[-1]:
        keys.append(tag + ":latest")
    return keys


def lookup(registry, tag):
    if not isinstance(registry, dict):
        return None
    for key in _keys(tag):
        hit = registry.get(key)
        if isinstance(hit, dict) and hit.get("size_mb"):
            return hit
    return None


def record(model_name, size_bytes, digest="", quantization="", registry=None):
    """记录一次拉取的实际体积，返回 (registry, info, drift_warning)。

    drift_warning：此前有记录且体积变化超过 10% 时给出旧/新体积，否则为空串。
    """
    reg = dict(registry) if isinstance(registry, dict) else load()
    size_mb = int(round(size_bytes / (1024 * 1024))) if size_bytes else 0
    if not model_name or size_mb <= 0:
        return reg, None, ""
    old = lookup(reg, model_name) or {}
    drift = ""
    old_mb = int(old.get("size_mb") or 0)
    if old_mb and abs(size_mb - old_mb) / float(old_mb) > DRIFT_THRESHOLD:
        drift = (f"模型 {model_name} 实际体积与上次记录不同：{old_mb} MB → {size_mb} MB，"
                 f"上游镜像可能换了权重或量化，显存预算已按新体积校准")
    info = {
        "name": model_name,
        "size_mb": size_mb,
        "digest": str(digest or "")[:64],
        "quantization": str(quantization or ""),
        "recorded_at": int(time.time()),
    }
    for key in _keys(model_name):
        # 仅保留第一次写入的规范化键，避免同名多份键导致漂移检测重复触发
        if key in reg and key != model_name:
            reg.pop(key, None)
    reg[model_name] = info
    save(reg)
    return reg, info, drift
