"""把生成好的字幕作为软字幕轨直接写入原视频（不生成副本视频）。

只做封装（remux）：视频流、音频流、已有字幕流按原样复制，不重新编码；
新增的字幕轨来自生成的两个 SRT（中文/双语 与 原文）。输出统一为 Matroska（.mkv）：
  - 原视频本来就是 .mkv：写临时文件校验无误后原地替换原文件；
  - 原视频是其它容器（mp4 / mov / avi …）：生成同目录同名的 <原名>.mkv 后删除原文件。
任何一步失败或取消都不会改动原视频，也不留下临时文件。
"""

import os
import re
import time
from fractions import Fraction

from .errors import CancelledError, EmbedError

_TB = Fraction(1, 1000)
_DISP_DEFAULT = 1  # AV_DISPOSITION_DEFAULT：播放器自动选中的默认轨
_TC_RE = re.compile(
    r"^(\d+):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d+):(\d{2}):(\d{2})[,.](\d{1,3})"
)
_SRC_LANG_ISO = {"en": "eng", "ja": "jpn"}


def _to_ms(h, m, s, frac):
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(frac.ljust(3, "0")[:3])


def parse_srt(text):
    """解析 SRT 文本，返回 [(start_ms, end_ms, text)]，text 里的换行用字面量 ``\\N`` 表示。

    字幕轨里多行文本要用 ``\\N`` 分隔（Matroska 的 S_TEXT/UTF8 约定）。
    """
    cues = []
    clean = (text or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    for block in re.split(r"\n\s*\n", clean.strip()):
        lines = block.split("\n")
        pos = 0
        while pos < len(lines) and not lines[pos].strip():
            pos += 1
        if pos < len(lines) and lines[pos].strip().isdigit():
            pos += 1
            while pos < len(lines) and not lines[pos].strip():
                pos += 1
        if pos >= len(lines):
            continue
        match = _TC_RE.match(lines[pos].strip())
        if not match:
            continue
        g = match.groups()
        start = _to_ms(*g[:4])
        end = _to_ms(*g[4:])
        if end <= start:
            continue
        body = [ln.strip() for ln in lines[pos + 1:] if ln.strip()]
        if not body:
            continue
        cues.append((start, end, "\\N".join(body)))
    cues.sort(key=lambda c: (c[0], c[1]))
    return cues


def _read_text(path):
    with open(path, "r", encoding="utf-8-sig", errors="replace") as fh:
        return fh.read()


def subtitle_tracks(main_srt, orig_srt, bilingual=True, source_lang=None):
    """由两份 SRT 组装待写入的字幕轨：[(标题, 语言代码, cues)]。"""
    tracks = []
    if main_srt and os.path.isfile(main_srt):
        cues = parse_srt(_read_text(main_srt))
        if cues:
            tracks.append(("中文（双语）" if bilingual else "中文", "zho", cues))
    if orig_srt and os.path.isfile(orig_srt):
        cues = parse_srt(_read_text(orig_srt))
        if cues:
            lang = _SRC_LANG_ISO.get((source_lang or "").lower(), "und")
            tracks.append(("原文", lang, cues))
    return tracks


def final_video_path(video_path):
    """写入字幕后视频的最终路径（不生成副本）。

    - 原视频是 ``.mkv``：原地替换，路径不变；
    - 其它容器（mp4 / mov / avi …）：替换为同目录同名的 ``<原名>.mkv``，原文件随后删除。
    """
    video_path = os.path.abspath(video_path)
    stem, ext = os.path.splitext(video_path)
    if ext.lower() == ".mkv":
        return video_path
    return stem + ".mkv"


def _remove_quietly(path):
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except OSError:
        pass


def _verify(path, expect_subtitles):
    import av

    try:
        with av.open(path) as container:
            subs = [s for s in container.streams if s.type == "subtitle"]
            avs = [s for s in container.streams if s.type in ("video", "audio")]
            if not avs:
                raise EmbedError("合并结果缺少音视频轨")
            if len(subs) < expect_subtitles:
                raise EmbedError("合并结果缺少字幕轨")
    except EmbedError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise EmbedError(f"合并结果校验失败：{exc}") from None


def mux_subtitles(video_path, tracks, out_path, progress=None, cancelled=None):
    """把 ``tracks`` 作为软字幕轨写入 ``video_path`` 的新文件 ``out_path``（Matroska），音视频流直接复制。

    - ``video_path``：原视频路径（只读）
    - ``tracks``：``subtitle_tracks()`` 的返回值
    - ``out_path``：输出路径；已存在会被覆盖
    - ``progress``：可选回调 ``progress(0.0~1.0)``
    - ``cancelled``：可选回调 ``cancelled() -> bool``；返回真时抛 ``CancelledError``
    """
    if not video_path or not os.path.isfile(video_path):
        raise EmbedError("找不到原视频文件")
    if not tracks:
        raise EmbedError("没有可合并的字幕内容（请先生成字幕）")
    try:
        import av
    except Exception as exc:  # noqa: BLE001
        raise EmbedError(f"缺少视频处理组件 PyAV：{exc}") from None

    out_dir = os.path.dirname(os.path.abspath(out_path))
    if not os.path.isdir(out_dir):
        raise EmbedError(f"输出目录不存在：{out_dir}")
    tmp_path = os.path.join(out_dir, f".{os.path.basename(out_path)}.{os.getpid()}.part")

    try:
        inp = av.open(video_path)
    except Exception as exc:  # noqa: BLE001
        raise EmbedError(f"无法打开原视频：{exc}") from None

    try:
        with inp:
            try:
                out = av.open(tmp_path, "w", format="matroska")
            except Exception as exc:  # noqa: BLE001
                raise EmbedError(f"无法创建输出文件（{out_dir}）：{exc}") from None

            with out:
                new_titles = {title for title, _lang, _cues in tracks}
                streams = {}
                for st in inp.streams:
                    if st.type not in ("video", "audio", "subtitle"):
                        continue
                    # 旧字幕轨里与本次同名的（例如对已合并过的视频再次合并）不复制，避免重复
                    if st.type == "subtitle" and (st.metadata or {}).get("title") in new_titles:
                        continue
                    try:
                        out_stream = out.add_stream_from_template(template=st)
                    except Exception:  # noqa: BLE001
                        continue
                    # 模板复制不会带上轨道标记，这里还原原视频的 disposition（default / forced 等），
                    # 否则播放器会认为所有轨都不是默认轨
                    try:
                        disp = int(st.disposition)
                        if st.type == "subtitle":
                            # 默认字幕轨让给本次合并的「中文（双语）」，原字幕轨保留但不默认选中
                            disp &= ~_DISP_DEFAULT
                        out_stream.disposition = disp
                    except Exception:  # noqa: BLE001
                        pass
                    streams[st.index] = out_stream
                if not any(s.type in ("video", "audio") for s in streams.values()):
                    raise EmbedError("原视频里没有可复制的音视频轨")
                # 保证视频 / 音频至少各有一条默认轨（原视频没标默认时由第一条担任）
                for kind in ("video", "audio"):
                    group = [s for s in streams.values() if s.type == kind]
                    if group and not any(int(s.disposition) & _DISP_DEFAULT for s in group):
                        try:
                            group[0].disposition = int(group[0].disposition) | _DISP_DEFAULT
                        except Exception:  # noqa: BLE001
                            pass

                sub_streams = {}
                pending = []
                for track_index, (title, lang, cues) in enumerate(tracks):
                    sub = out.add_mux_stream("srt")
                    sub.time_base = _TB
                    try:
                        sub.metadata["title"] = title
                        sub.metadata["language"] = lang
                    except Exception:  # noqa: BLE001
                        pass
                    try:
                        # 第一条字幕轨（中文/双语）设为默认轨：播放器打开副本直接显示字幕；
                        # 其余轨（原文）不设默认，需在播放器「字幕」菜单里切换
                        sub.disposition = _DISP_DEFAULT if track_index == 0 else 0
                    except Exception:  # noqa: BLE001
                        pass
                    sub_streams[id(sub)] = sub
                    for start, end, text in cues:
                        pending.append((start, sub, end, text))
                pending.sort(key=lambda item: (item[0], id(item[1])))

                total_cues = len(pending)
                pos = 0

                def emit_cue(item):
                    start, sub, end, text = item
                    packet = av.Packet(text.encode("utf-8"))
                    packet.stream = sub
                    packet.pts = start
                    packet.dts = start
                    packet.duration = max(1, end - start)
                    packet.time_base = _TB
                    out.mux(packet)

                def flush_until(t_ms):
                    nonlocal pos
                    while pos < total_cues and pending[pos][0] <= t_ms:
                        emit_cue(pending[pos])
                        pos += 1

                duration = float(inp.duration or 0) / 1_000_000.0
                last_report = 0.0

                for packet in inp.demux():
                    if cancelled and cancelled():
                        raise CancelledError()
                    out_stream = streams.get(packet.stream.index)
                    if out_stream is None or packet.dts is None:
                        continue
                    t_ms = None
                    try:
                        tb = packet.time_base or packet.stream.time_base
                        ts = packet.pts if packet.pts is not None else packet.dts
                        if tb is not None and ts is not None:
                            t_ms = float(ts * tb) * 1000.0
                    except Exception:  # noqa: BLE001
                        t_ms = None
                    if t_ms is not None:
                        flush_until(t_ms)
                    packet.stream = out_stream
                    out.mux(packet)
                    if progress and duration > 0 and t_ms is not None:
                        now = time.monotonic()
                        if now - last_report > 0.35:
                            last_report = now
                            progress(min(0.98, max(0.0, t_ms / 1000.0 / duration)))

                while pos < total_cues:
                    if cancelled and cancelled():
                        raise CancelledError()
                    emit_cue(pending[pos])
                    pos += 1
                if progress:
                    progress(1.0)

        _verify(tmp_path, expect_subtitles=len(tracks))
        os.replace(tmp_path, out_path)
    except CancelledError:
        _remove_quietly(tmp_path)
        raise
    except EmbedError:
        _remove_quietly(tmp_path)
        raise
    except Exception as exc:  # noqa: BLE001
        _remove_quietly(tmp_path)
        raise EmbedError(f"合并字幕失败：{exc}") from None

    return out_path


def merge_into_video(video_path, tracks, progress=None, cancelled=None):
    """把字幕直接写入原视频，**不生成副本视频**。

    - 原视频是 ``.mkv``：先写同目录临时文件，校验通过后原地替换原文件；
    - 原视频是其它容器：写同目录同名的 ``<原名>.mkv``，成功后再删除原文件；
    - 失败或取消：删除临时文件，原视频保持原样。
    返回最终视频路径（可能是原路径，也可能是 ``<原名>.mkv``）。
    """
    if not video_path or not os.path.isfile(video_path):
        raise EmbedError("找不到原视频文件")
    src = os.path.abspath(video_path)
    out_dir = os.path.dirname(src)
    final = final_video_path(src)
    temp_out = os.path.join(
        out_dir, ".%s.embed-%d.tmp" % (os.path.splitext(os.path.basename(final))[0], os.getpid())
    )
    _remove_quietly(temp_out)
    try:
        mux_subtitles(src, tracks, temp_out, progress=progress, cancelled=cancelled)
        try:
            os.replace(temp_out, final)
        except OSError as exc:
            raise EmbedError(
                "无法替换视频文件（可能正被播放器或其它程序占用，请关闭后重试）：%s" % exc
            ) from None
        if os.path.normcase(final) != os.path.normcase(src):
            try:
                os.remove(src)
            except OSError as exc:
                raise EmbedError(
                    "字幕已写入 %s，但原视频 %s 无法删除（可能正被占用，请关闭后手动删除原文件）：%s"
                    % (os.path.basename(final), os.path.basename(src), exc)
                ) from None
    except (CancelledError, EmbedError):
        _remove_quietly(temp_out)
        raise
    except Exception as exc:  # noqa: BLE001
        _remove_quietly(temp_out)
        raise EmbedError(f"写入字幕到视频失败：{exc}") from None
    return final
