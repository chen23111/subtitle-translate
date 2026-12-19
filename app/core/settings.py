"""用户设置：目前只有「下载位置」（模型 / 语音识别权重 / Ollama 安装包保存根目录）。

配置文件固定放在 <runtime>\\config\\settings.json，不随下载位置移动；
若文件缺失或损坏，按默认位置（runtime 目录）处理。
"""

import json
import os

from . import storage

FILE_NAME = "settings.json"
KEY_DATA_DIR = "data_dir"


def path():
    return os.path.join(storage.runtime_root(), "config", FILE_NAME)


def load():
    """读取设置；缺失或损坏时返回空字典。"""
    try:
        with open(path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save(data):
    target = path()
    os.makedirs(os.path.dirname(target), exist_ok=True)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data if isinstance(data, dict) else {}, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, target)


def data_dir_setting():
    """用户设置的下载位置（绝对路径）；未设置返回空串。"""
    value = load().get(KEY_DATA_DIR)
    return value.strip() if isinstance(value, str) else ""


def set_data_dir(folder):
    """保存下载位置；folder 为空表示恢复默认（runtime 目录）。返回生效的路径。"""
    data = load()
    if folder and folder.strip():
        data[KEY_DATA_DIR] = os.path.abspath(folder.strip())
    else:
        data.pop(KEY_DATA_DIR, None)
    save(data)
    return storage.data_root()
