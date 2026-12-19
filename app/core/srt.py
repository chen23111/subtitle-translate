"""SRT 结构保护：时间轴清洗、换行排版、序列化与校验。"""

import re
import unicodedata


def _is_wide(ch):
    return unicodedata.east_asian_width(ch) in ("W", "F")


def _clean(text):
    text = re.sub(r"\s+", " ", (text or "").replace("\u200b", " ")).strip()
    return text


def wrap_text(text, max_cjk=17, max_latin=42):
    """按字幕阅读习惯折行：中文按全角字宽，英文按单词宽度。"""
    text = _clean(text)
    if not text:
        return []
    if any(_is_wide(c) for c in text):
        lines, cur, width = [], "", 0.0
        for ch in text:
            w = 1.0 if _is_wide(ch) else 0.55
            if width + w > max_cjk and cur:
                # 行首不留标点：允许标点挂在行尾
                if ch in "，。！？、；：,.!?;:":
                    cur += ch
                    lines.append(cur)
                    cur, width = "", 0.0
                    continue
                lines.append(cur)
                cur, width = "", 0.0
            cur += ch
            width += w
        if cur:
            lines.append(cur)
        return [ln.strip() for ln in lines if ln.strip()]
    # 拉丁文本按单词折行
    words = text.split(" ")
    lines, cur = [], ""
    for word in words:
        candidate = word if not cur else cur + " " + word
        if len(candidate) > max_latin and cur:
            lines.append(cur)
            cur = word
        else:
            cur = candidate
    if cur:
        lines.append(cur)
    return lines


def sanitize_segments(segments):
    """把 ASR 片段整理成无重叠、时长为正、按时间升序的字幕条目。"""
    items = []
    for seg in segments or []:
        text = _clean(seg.get("text", ""))
        if not text:
            continue
        try:
            start = max(0.0, float(seg.get("start", 0.0)))
            end = float(seg.get("end", start + 0.4))
        except (TypeError, ValueError):
            continue
        if end <= start:
            end = start + 0.4
        items.append({"start": start, "end": end, "src": text, "zh": ""})
    items.sort(key=lambda s: (s["start"], s["end"]))
    result = []
    for item in items:
        if result:
            prev = result[-1]
            if item["start"] < prev["end"]:
                item["start"] = prev["end"] + 0.01
            if item["end"] - item["start"] < 0.3:
                item["end"] = item["start"] + 0.3
        result.append(item)
    for idx, item in enumerate(result, start=1):
        item["idx"] = idx
    return result


def timecode(seconds):
    ms = int(round(max(0.0, seconds) * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


_TC_RE = re.compile(r"^(\d{2}):(\d{2}):(\d{2}),(\d{3}) --> (\d{2}):(\d{2}):(\d{2}),(\d{3})$")


def _tc_to_ms(value):
    h, m, s, ms = value
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)


def build_srt(cues, bilingual=True, source_only=False):
    """由 cues 生成 SRT 文本。cues 需含 idx / start / end / src / zh（缺 zh 时用 src）。"""
    blocks = []
    for cue in cues:
        src_lines = wrap_text(cue.get("src", ""))
        zh_lines = wrap_text(cue.get("zh") or cue.get("src", ""))
        lines = [str(cue["idx"]), f"{timecode(cue['start'])} --> {timecode(cue['end'])}"]
        if source_only:
            lines.extend(src_lines)
        elif bilingual:
            lines.extend(src_lines)
            lines.extend(zh_lines)
        else:
            lines.extend(zh_lines)
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks) + "\n"


def validate_srt(text, expected_count):
    """校验生成的 SRT：序号连续、时间码合法、无空文本、不重叠、条目数一致。"""
    errors = []
    normalized = text.replace("\r\n", "\n").strip()
    if not normalized:
        return ["字幕内容为空"]
    blocks = re.split(r"\n{2,}", normalized)
    if len(blocks) != expected_count:
        errors.append(f"字幕条数不一致：期望 {expected_count}，实际 {len(blocks)}")
    prev_end = -1
    for pos, block in enumerate(blocks, start=1):
        lines = block.split("\n")
        if len(lines) < 3:
            errors.append(f"第 {pos} 条结构不完整")
            continue
        if lines[0].strip() != str(pos):
            errors.append(f"第 {pos} 条序号异常：{lines[0]!r}")
        match = _TC_RE.match(lines[1].strip())
        if not match:
            errors.append(f"第 {pos} 条时间码格式错误：{lines[1]!r}")
            continue
        g = match.groups()
        start = _tc_to_ms(g[:4])
        end = _tc_to_ms(g[4:])
        if end <= start:
            errors.append(f"第 {pos} 条时间码倒置")
        if start < prev_end:
            errors.append(f"第 {pos} 条与上一条时间重叠")
        prev_end = end
        if not any(ln.strip() for ln in lines[2:]):
            errors.append(f"第 {pos} 条文本为空")
        for ln in lines[2:]:
            if "-->" in ln:
                errors.append(f"第 {pos} 条文本包含非法时间轴标记")
    return errors
