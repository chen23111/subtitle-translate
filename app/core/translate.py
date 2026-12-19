"""字幕翻译：上下文对照、批量请求、格式解析与失败重试阶梯。"""

import json
import re

from .errors import CancelledError, OllamaError

SYSTEM_PROMPT = """你是一名专业的影视字幕翻译，只负责翻译，不做解释。
把用户给出的每条字幕翻译成简体中文：自然、口语化、简洁，符合电影字幕的阅读习惯。
严格遵守以下规则：
1. 只输出「[编号] 译文」格式，每行一条；编号必须与输入完全一致。不增删条目、不合并条目、不解释、不加代码块或任何多余文字。
2. 每条译文保持单行；不要给译文加引号，不要附上原文。
3. 人名、地名、称谓、专有名词在整部影片中保持统一译法。
4. 音乐、拟声标注（如 ♪、[音乐]）保留符号并自然译成中文。
5. 「上文对照」只用于理解剧情和人物关系，绝对不要翻译或输出它们。"""

JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "translations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"id": {"type": "integer"}, "text": {"type": "string"}},
                "required": ["id", "text"],
            },
        }
    },
    "required": ["translations"],
}

LANG_NAMES = {"en": "英语", "ja": "日语", "zh": "中文", "ko": "韩语", "fr": "法语", "de": "德语", "es": "西班牙语"}


def language_label(code):
    code = (code or "").strip()
    if not code:
        return "未知"
    base = code.split("-")[0].lower()
    return f"{LANG_NAMES.get(base, code)}（{base}）"


def build_messages(pairs, batch, src_lang, reminder=None, json_mode=False):
    """构造一轮对话。pairs 为历史 (原文, 译文) 对，batch 为 [(id, 原文)]。"""
    lines = []
    history = pairs[-12:]
    if history:
        lines.append("上文对照（仅供理解，不要翻译、不要输出）：")
        for i, (src, tgt) in enumerate(history, start=1):
            lines.append(f"({i}) {src} → {tgt}")
        lines.append("")
    label = LANG_NAMES.get((src_lang or "").split("-")[0].lower(), src_lang or "原语言")
    lines.append(f"请把以下字幕翻译成简体中文（源语言：{label}）：")
    for cid, text in batch:
        lines.append(f"[{cid}] {text}")
    if reminder:
        lines.append("")
        lines.append(reminder)
    if json_mode:
        lines.append("")
        lines.append('输出要求（覆盖上面的格式要求）：只输出一个 JSON 对象，形如 {"translations":[{"id": 编号, "text": "中文译文"}]}，'
                     "必须覆盖上面待翻译的每一个编号，不要输出 JSON 以外的任何字符。")
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": "\n".join(lines)},
    ]


_LINE_RE = re.compile(r"^\s*(?:[-*]\s*)?\[(\d{1,6})\]\s*(.+?)\s*$")


def parse_lines(content, ids):
    """解析「[编号] 译文」行式输出。全部编号齐全且非空才返回 dict，否则返回 None。"""
    found = {}
    for raw in (content or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("```"):
            continue
        match = _LINE_RE.match(line)
        if not match:
            continue
        cid = int(match.group(1))
        text = match.group(2).strip().strip('"“”').strip()
        if cid in ids and text:
            found.setdefault(cid, text)
    if all(i in found for i in ids):
        return found
    return None


def parse_json(content, ids):
    text = (content or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
    except Exception:
        return None
    items = None
    if isinstance(data, dict):
        for key in ("translations", "items", "data", "result"):
            if isinstance(data.get(key), list):
                items = data[key]
                break
        if items is None and isinstance(data.get("translations"), dict):
            return {int(k): str(v).strip() for k, v in data["translations"].items()
                    if str(v).strip() and all(k.isdigit() and int(k) in ids for k, v in data["translations"].items())}
    elif isinstance(data, list):
        items = data
    if not isinstance(items, list):
        return None
    found = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        cid = item.get("id", item.get("index", item.get("编号")))
        val = item.get("text", item.get("translation", item.get("译文")))
        try:
            cid = int(cid)
        except (TypeError, ValueError):
            continue
        if cid in ids and isinstance(val, str) and val.strip():
            found.setdefault(cid, val.strip())
    return found if all(i in found for i in ids) else None


def _chat_options(ctx, batch_len):
    return {
        "temperature": 0.2,
        "top_p": 0.9,
        "repeat_penalty": 1.1,
        "num_ctx": int(ctx),
        "num_predict": max(256, min(2048, batch_len * 96)),
    }


def _timeout(batch_len):
    return max(150, min(900, 90 + batch_len * 35))


def _is_think_model(model):
    # 含社区镜像，如 huihui_ai/qwen3-abliterated:8b，同样需要关闭思考模式
    return "qwen3" in (model or "").lower()


def _try_batch(client, model, batch, pairs, src_lang, ctx, log, json_mode=False):
    ids = {i for i, _ in batch}
    think = _is_think_model(model)
    opts = _chat_options(ctx, len(batch))

    def call(reminder=None):
        messages = build_messages(pairs, batch, src_lang, reminder=reminder, json_mode=json_mode)
        fmt = JSON_SCHEMA if json_mode else None
        content = client.chat(model, messages, options=opts, keep_alive="10m", think_false=think,
                              fmt=fmt, timeout=_timeout(len(batch)))
        return parse_json(content, ids) if json_mode else parse_lines(content, ids)

    try:
        result = call()
        if result:
            return result
    except OllamaError as exc:
        log(f"[警告] 模型请求异常：{exc}")
        return None
    # 格式不完整：带上"缺什么"再提醒一次
    try:
        reminder = "上一次的输出格式不完整。请只为下面这些编号各输出一行「[编号] 译文」，不要输出任何其他文字：" + \
                   " ".join(f"[{i}]" for i in sorted(ids))
        return call(reminder)
    except OllamaError as exc:
        log(f"[警告] 模型请求异常：{exc}")
        return None


def _translate_chunk(client, model, batch, pairs, src_lang, ctx, log, depth=0):
    """行式 → JSON schema → 批次折半 → 逐条，逐级降级直到成功或确认失败。"""
    result = _try_batch(client, model, batch, pairs, src_lang, ctx, log, json_mode=False)
    if result:
        return result
    result = _try_batch(client, model, batch, pairs, src_lang, ctx, log, json_mode=True)
    if result:
        return result
    if len(batch) <= 1 or depth >= 6:
        return {}
    mid = len(batch) // 2
    log(f"[重试] 本批 {len(batch)} 条返回格式异常，拆成两批重试")
    merged = {}
    for part in (batch[:mid], batch[mid:]):
        merged.update(_translate_chunk(client, model, part, pairs, src_lang, ctx, log, depth + 1))
    return merged


def translate_all(client, model, cues, ctx, src_lang, log, cancel_check, progress, batch_size=10):
    """翻译全部 cues（就地写入 cue['zh']）。返回未成功条数。"""
    total = len(cues)
    if total == 0:
        return 0
    pairs = []
    warnings = 0
    for start in range(0, total, batch_size):
        if cancel_check():
            raise CancelledError()
        chunk = cues[start:start + batch_size]
        batch = [(c["idx"], c["src"]) for c in chunk]
        result = _translate_chunk(client, model, batch, list(pairs), src_lang, ctx, log)
        for cue in chunk:
            translated = (result.get(cue["idx"]) or "").strip()
            if not translated:
                translated = cue["src"]
                warnings += 1
                log(f"[警告] 第 {cue['idx']} 条翻译未成功，已保留原文")
            cue["zh"] = translated.replace("\n", " ").strip()
            pairs.append((cue["src"], cue["zh"]))
            if len(pairs) > 24:
                pairs = pairs[-24:]
        done = min(total, start + len(chunk))
        progress(done / total)
    return warnings
