import re
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.core import model_table, srt, translate, gpu


# --------------------------- model_table --------------------------- #
def test_recommend_12gb_prefers_14b_at_reduced_ctx():
    rec = model_table.recommend(11264)
    assert rec, "12GB 档应至少有一个可用模型"
    top = rec[0]
    assert top["tag"] == "qwen2.5:14b"
    assert top["mode"] == "gpu_only"
    assert top["ctx"] == 4096
    assert top["need_mb"] <= 11264 * 0.97


def test_recommend_8gb_prefers_7b_and_fits_budget():
    rec = model_table.recommend(7168)
    assert rec[0]["tag"] == "qwen3:8b"  # 8.2B 参数量优先，但必须能装下
    assert rec[0]["mode"] == "gpu_only"
    assert rec[0]["need_mb"] <= 7168 * 0.97
    tags = [m["tag"] for m in rec]
    assert "qwen2.5:7b" in tags
    assert "qwen2.5:14b" not in tags


def test_recommend_tiny_budget_falls_back_to_mixed_or_none():
    assert model_table.recommend(0) == []
    mixed = model_table.recommend(1024)
    assert mixed and all(m["mode"] == "mixed" for m in mixed)
    assert model_table.recommend(200) == []


def test_need_grows_with_context():
    m = model_table.MODELS[0]
    assert model_table.need_mb(m, 8192) > model_table.need_mb(m, 4096)
    assert model_table.kv_mb(m, 4096) > 0


def test_all_models_have_uncensored_variant_with_valid_tag():
    tags = set()
    for base in model_table.MODELS:
        unc = base.get("uncensored")
        assert unc and unc != base["tag"], base["tag"]
        assert ":" in unc and "/" in unc, unc  # 社区镜像形如 owner/name:tag
        assert unc not in tags, "无审查镜像不应重复"
        tags.add(unc)


def test_uncensored_tags_are_pinned_not_latest():
    for base in model_table.MODELS:
        assert not base["uncensored"].endswith(":latest"), "镜像 tag 必须固定具体量化，避免上游改默认"
    llama = next(m for m in model_table.MODELS if m["tag"] == "llama3.1:8b")
    assert llama["uncensored"] == "mannix/llama3.1-8b-abliterated:q4_k_m"


def test_llama3_2_3b_uncensored_uses_measured_weight_size():
    base = next(m for m in model_table.MODELS if m["tag"] == "llama3.2:3b")
    assert base["weights_mb"] == 2000
    unc = model_table.with_variant(base, True)
    assert unc["weights_mb"] == 2200  # 实测 llama3.2-abliterate:3b 约 2.2GB
    assert model_table.with_variant(base, False)["weights_mb"] == 2000
    assert model_table.need_mb(unc, 4096) > model_table.need_mb(base, 4096)


def test_with_variant_swaps_tag_and_keeps_budget():
    base = next(m for m in model_table.MODELS if m["tag"] == "qwen2.5:14b")
    std = model_table.with_variant(base, False)
    assert std["tag"] == "qwen2.5:14b" and std["uncensored"] is False

    unc = model_table.with_variant(base, True)
    assert unc["tag"] == "huihui_ai/qwen2.5-abliterate:14b"
    assert unc["base_tag"] == "qwen2.5:14b"
    assert unc["uncensored"] is True
    # 预算字段随标准版：同尺寸同量化估算一致
    for ctx in model_table.CTX_OPTIONS:
        assert model_table.need_mb(unc, ctx) == model_table.need_mb(std, ctx)
    assert model_table.plan_model(unc, 11264) == model_table.plan_model(std, 11264)


# ------------------------------- srt ------------------------------- #
def test_timecode_and_wrapping():
    assert srt.timecode(3661.5) == "01:01:01,500"
    lines = srt.wrap_text("这是一个比较长的中文字幕句子用来测试自动换行是否正常工作")
    assert len(lines) >= 2
    assert all(len(ln) <= 19 for ln in lines)
    eng = srt.wrap_text("This is a fairly long English subtitle line that should wrap at word boundaries nicely")
    assert len(eng) >= 2 and all(not ln.startswith(" ") for ln in eng)


def test_sanitize_resolves_overlap_and_empty():
    segs = [
        {"start": 0.0, "end": 2.0, "text": " Hello "},
        {"start": 1.5, "end": 3.0, "text": "World"},
        {"start": 4.0, "end": 4.0, "text": "   "},
        {"start": 3.0, "end": 3.0, "text": "Edge"},
    ]
    cues = srt.sanitize_segments(segs)
    assert [c["idx"] for c in cues] == [1, 2, 3]
    assert cues[0]["src"] == "Hello"
    for prev, cur in zip(cues, cues[1:]):
        assert cur["start"] >= prev["end"]
    for c in cues:
        assert c["end"] > c["start"]


def test_build_and_validate_srt_bilingual_and_source_only():
    cues = [
        {"idx": 1, "start": 0.5, "end": 2.25, "src": "Hello there", "zh": "你好"},
        {"idx": 2, "start": 2.5, "end": 5.0, "src": "How are you doing today?", "zh": "你今天过得怎么样？"},
    ]
    text = srt.build_srt(cues, bilingual=True)
    assert srt.validate_srt(text, 2) == []
    blocks = text.strip().split("\n\n")
    assert "Hello there" in blocks[0] and "你好" in blocks[0]
    assert blocks[0].splitlines()[1] == "00:00:00,500 --> 00:00:02,250"

    zh_only = srt.build_srt(cues, bilingual=False)
    assert "Hello there" not in zh_only and "你好" in zh_only
    assert srt.validate_srt(zh_only, 2) == []

    orig = srt.build_srt(cues, source_only=True)
    assert "Hello there" in orig and "你好" not in orig
    assert srt.validate_srt(orig, 2) == []

    broken = text.replace("[2]".replace("[", "").replace("]", ""), "x")
    broken = "1\n00:00:00,500 --> 00:00:02,250\n你好\n\n3\n00:00:00,500 --> 00:00:02,250\n坏\n"
    assert srt.validate_srt(broken, 2)


# ----------------------------- translate ---------------------------- #
def _requested_ids(user_content):
    return [int(x) for x in re.findall(r"^\[(\d+)\] .+$", user_content, re.M)]


class EchoClient:
    def __init__(self, fail_ids=None):
        self.fail_ids = set(fail_ids or [])
        self.calls = 0

    def chat(self, model, messages, **kwargs):
        self.calls += 1
        user = messages[-1]["content"]
        ids = _requested_ids(user)
        if any(i in self.fail_ids for i in ids):
            return "抱歉，我无法处理这些字幕。"
        text = {i: f"译{m.group(1)}" for i, _, m in []}  # placeholder
        out = []
        for line in user.splitlines():
            m = re.match(r"^\[(\d+)\] (.+)$", line)
            if m:
                out.append(f"[{m.group(1)}] 译{m.group(2)}")
        return "\n".join(out)


def test_translate_all_batches_and_fills_zh():
    cues = srt.sanitize_segments([{"start": i * 2.0, "end": i * 2.0 + 1.5, "text": f"line {i}"} for i in range(12)])
    client = EchoClient()
    progress = []
    warnings = translate.translate_all(client, "qwen2.5:14b", cues, 4096, "en", lambda _m: None,
                                       lambda: False, progress.append, batch_size=10)
    assert warnings == 0
    assert all(c["zh"] == "译" + c["src"] for c in cues)
    assert progress[-1] == 1.0
    assert len(progress) == 2  # 12 条 / 每批 10 条


def test_translate_all_isolates_bad_cue():
    cues = srt.sanitize_segments([{"start": i * 2.0, "end": i * 2.0 + 1.5, "text": f"line {i}"} for i in range(8)])
    bad_id = cues[4]["idx"]
    client = EchoClient(fail_ids={bad_id})
    logs = []
    warnings = translate.translate_all(client, "qwen2.5:7b", cues, 4096, "ja", logs.append,
                                       lambda: False, lambda _f: None, batch_size=10)
    assert warnings == 1
    assert cues[4]["zh"] == cues[4]["src"]  # 失败条保留原文
    assert all(c["zh"].startswith("译") for i, c in enumerate(cues) if i != 4)
    assert any("重试" in m for m in logs)


def test_translate_think_flag_only_for_qwen3():
    calls = []

    class Grab:
        def chat(self, model, messages, **kwargs):
            calls.append(kwargs)
            return "\n".join(f"[{i}] 译{t}" for i, t in [(1, "a")])

    cues = srt.sanitize_segments([{"start": 0, "end": 1, "text": "a"}])
    translate.translate_all(Grab(), "qwen3:8b", cues, 4096, "en", lambda _m: None, lambda: False, lambda _p: None)
    assert calls[0].get("think_false") is True
    calls.clear()
    cues = srt.sanitize_segments([{"start": 0, "end": 1, "text": "a"}])
    translate.translate_all(Grab(), "qwen2.5:7b", cues, 4096, "en", lambda _m: None, lambda: False, lambda _p: None)
    assert calls[0].get("think_false") is False


def test_translate_uncensored_qwen3_disables_thinking():
    calls = []

    class Grab:
        def chat(self, model, messages, **kwargs):
            calls.append((model, kwargs))
            return "[1] 译a"

    cues = srt.sanitize_segments([{"start": 0, "end": 1, "text": "a"}])
    translate.translate_all(Grab(), "huihui_ai/qwen3-abliterated:8b", cues, 4096, "en",
                            lambda _m: None, lambda: False, lambda _p: None)
    assert calls[0][1].get("think_false") is True
    cues = srt.sanitize_segments([{"start": 0, "end": 1, "text": "a"}])
    translate.translate_all(Grab(), "huihui_ai/qwen2.5-abliterate:7b", cues, 4096, "en",
                            lambda _m: None, lambda: False, lambda _p: None)
    assert calls[1][1].get("think_false") is False


def test_parse_lines_and_json_contracts():
    assert translate.parse_lines("[1] 你好\n[2] 世界", {1, 2}) == {1: "你好", 2: "世界"}
    assert translate.parse_lines("[1] 你好", {1, 2}) is None  # 缺条
    assert translate.parse_lines("```\n[1] 你好\n[2] 世界\n```", {1, 2}) == {1: "你好", 2: "世界"}
    payload = '```json\n{"translations":[{"id":1,"text":"你好"},{"id":2,"text":"世界"}]}\n```'
    assert translate.parse_json(payload, {1, 2}) == {1: "你好", 2: "世界"}
    assert translate.parse_json('{"translations":[{"id":1,"text":"你好"}]}', {1, 2}) is None


def test_history_pairs_are_bilingual_not_numbered():
    msgs = translate.build_messages([("Hello", "你好")], [(5, "Hi")], "en")
    user = msgs[1]["content"]
    assert "Hello → 你好" in user
    assert "[5] Hi" in user
    assert "[1] Hello" not in user  # 历史不带编号，避免与字幕编号冲突
    assert translate.LANG_NAMES["ja"] == "日语"


# -------------------------------- gpu ------------------------------- #
def test_memory_info_returns_positive_numbers():
    total, avail = gpu.memory_info()
    assert isinstance(total, int) and isinstance(avail, int)
    if sys.platform != "win32":
        assert gpu.analyze()["discrete"] is False


# --------------------------- ollama_setup -------------------------- #
import zipfile

from app.core import ollama, ollama_setup
from app.core.errors import SubtitleError


def _make_zip(path, entries):
    with zipfile.ZipFile(str(path), "w") as zf:
        for name, data in entries.items():
            zf.writestr(name, data)


def test_extract_zip_flat_and_nested(tmp_path):
    flat = tmp_path / "flat.zip"
    _make_zip(flat, {"ollama.exe": b"MZfake", "lib/ollama/a.dll": b"x"})
    dest = tmp_path / "tools" / "ollama"
    exe = ollama_setup.extract_zip(str(flat), str(dest))
    assert os.path.isfile(exe) and exe.endswith("ollama.exe")
    assert os.path.isfile(str(dest / "lib" / "ollama" / "a.dll"))

    nested = tmp_path / "nested.zip"
    _make_zip(nested, {"ollama-windows-amd64/ollama.exe": b"MZfake",
                       "ollama-windows-amd64/lib/ollama/b.dll": b"y"})
    dest2 = tmp_path / "tools2" / "ollama"
    exe2 = ollama_setup.extract_zip(str(nested), str(dest2))
    assert os.path.isfile(exe2)
    assert os.path.isfile(str(dest2 / "lib" / "ollama" / "b.dll"))


def test_extract_zip_rejects_zip_slip_and_invalid(tmp_path):
    bad = tmp_path / "bad.zip"
    _make_zip(bad, {"../evil.txt": b"oops", "ollama.exe": b"MZ"})
    try:
        ollama_setup.extract_zip(str(bad), str(tmp_path / "dest"))
        assert False, "should reject path traversal"
    except SubtitleError as exc:
        assert "非法路径" in str(exc)
    assert not (tmp_path / "evil.txt").exists()

    junk = tmp_path / "junk.zip"
    junk.write_bytes(b"not a zip")
    try:
        ollama_setup.extract_zip(str(junk), str(tmp_path / "dest2"))
        assert False, "should reject non-zip"
    except SubtitleError as exc:
        assert "不是有效" in str(exc)


def test_extract_zip_requires_ollama_exe(tmp_path):
    noexe = tmp_path / "noexe.zip"
    _make_zip(noexe, {"readme.txt": b"hello"})
    try:
        ollama_setup.extract_zip(str(noexe), str(tmp_path / "dest"))
        assert False
    except SubtitleError as exc:
        assert "ollama.exe" in str(exc)


def test_find_cli_prefers_portable_install(tmp_path, monkeypatch):
    root = tmp_path / "rt"
    portable = root / "tools" / "ollama" / "ollama.exe"
    portable.parent.mkdir(parents=True)
    portable.write_bytes(b"MZ")
    monkeypatch.setenv("OLLAMA_SUBTITLE_ROOT", str(root))
    monkeypatch.setattr(ollama.shutil, "which", lambda _name: None)
    assert ollama.find_cli() == str(portable)
    ost = ollama.status(timeout=0.2)
    assert ost["cli"] == str(portable)


def test_download_urls_env_override(monkeypatch):
    monkeypatch.setenv("OLLAMA_SUBTITLE_OLLAMA_URL", "https://mirror.example/ollama.zip")
    urls = ollama_setup.download_urls()
    assert urls[0] == "https://mirror.example/ollama.zip"
    assert any("ollama.com/download" in u for u in urls)


# --------------------------- calibration -------------------------- #
from app.core import calibration


def test_calibration_record_load_lookup_and_drift(tmp_path, monkeypatch):
    monkeypatch.setenv("OLLAMA_SUBTITLE_ROOT", str(tmp_path / "rt"))
    reg = {}
    mb = 1024 * 1024

    reg, info, drift = calibration.record(
        "huihui_ai/qwen2.5-abliterate:14b", 9216 * mb, "abc123", "Q4_K_M", registry=reg)
    assert info["size_mb"] == 9216 and info["quantization"] == "Q4_K_M" and drift == ""
    assert calibration.lookup(reg, "huihui_ai/qwen2.5-abliterate:14b")["size_mb"] == 9216

    loaded = calibration.load()
    assert loaded["huihui_ai/qwen2.5-abliterate:14b"]["size_mb"] == 9216

    reg, info, drift = calibration.record("mannix/llama3.1-8b-abliterated", 4800 * mb,
                                           registry=reg)
    assert calibration.lookup(reg, "mannix/llama3.1-8b-abliterated:latest")["size_mb"] == 4800

    reg, info, drift = calibration.record(
        "huihui_ai/qwen2.5-abliterate:14b", 12288 * mb, registry=reg)
    assert info["size_mb"] == 12288
    assert "9216" in drift and "12288" in drift
    reg, info, drift = calibration.record(
        "huihui_ai/qwen2.5-abliterate:14b", 12400 * mb, registry=reg)
    assert drift == ""


def test_calibration_ignores_corrupt_file(tmp_path, monkeypatch):
    monkeypatch.setenv("OLLAMA_SUBTITLE_ROOT", str(tmp_path / "rt2"))
    os.makedirs(os.path.join(str(tmp_path / "rt2"), "config"), exist_ok=True)
    with open(os.path.join(str(tmp_path / "rt2"), "config", "pulled_models.json"), "w", encoding="utf-8") as fh:
        fh.write("{not json")
    assert calibration.load() == {}


# ------------------- settings / 下载位置（下载目录可更换） ------------------- #
from app.core import settings, storage, ollama_setup, ollama, pipeline


def test_settings_data_dir_switches_download_roots(tmp_path, monkeypatch):
    rt = tmp_path / "rt"
    target = tmp_path / "D_drive" / "subtitle-data"
    monkeypatch.setenv("OLLAMA_SUBTITLE_ROOT", str(rt))

    # 未设置时全部落在 runtime 下
    assert storage.data_root() == str(rt)
    assert ollama_setup.downloads_dir() == os.path.join(str(rt), "downloads")
    assert ollama_setup.install_dir() == os.path.join(str(rt), "tools", "ollama")
    assert pipeline.asr_model_dir() == os.path.join(str(rt), "models", "asr")

    # 更改下载位置后：模型 / ASR 权重 / Ollama 安装包与程序都指向新目录
    assert settings.set_data_dir(str(target)) == str(target)
    assert storage.data_root() == str(target)
    assert ollama_setup.downloads_dir() == os.path.join(str(target), "downloads")
    assert os.path.isdir(os.path.join(str(target), "downloads"))
    assert ollama_setup.install_dir() == os.path.join(str(target), "tools", "ollama")
    assert pipeline.asr_model_dir() == os.path.join(str(target), "models", "asr")
    assert ollama.portable_models_dir() == os.path.join(str(target), "models", "ollama")
    # 设置文件仍保存在 runtime\config，不随下载位置移动
    assert os.path.isfile(os.path.join(str(rt), "config", "settings.json"))

    # 恢复默认
    assert settings.set_data_dir("") == str(rt)
    assert storage.data_root() == str(rt)
    assert ollama_setup.downloads_dir() == os.path.join(str(rt), "downloads")


def test_portable_spawn_env_and_detection_use_data_dir(tmp_path, monkeypatch):
    rt = tmp_path / "rt"
    target = tmp_path / "data"
    monkeypatch.setenv("OLLAMA_SUBTITLE_ROOT", str(rt))
    settings.set_data_dir(str(target))

    exe = target / "tools" / "ollama" / "ollama.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"MZ")
    assert ollama.is_portable_cli(str(exe)) is True
    env = ollama._spawn_env(str(exe))
    assert env["OLLAMA_MODELS"] == str(target / "models" / "ollama")
    assert os.path.isdir(str(target / "models" / "ollama"))

    # 旧 runtime 位置的便携 exe 仍识别为便携版，但模型目录跟随新的下载位置
    old_exe = rt / "tools" / "ollama" / "ollama.exe"
    old_exe.parent.mkdir(parents=True)
    old_exe.write_bytes(b"MZ")
    assert ollama.is_portable_cli(str(old_exe)) is True
    assert ollama._spawn_env(str(old_exe))["OLLAMA_MODELS"] == str(target / "models" / "ollama")

    # 系统安装的 Ollama 不注入 OLLAMA_MODELS（其模型目录由系统服务管理）
    assert ollama.is_portable_cli(r"C:\Program Files\Ollama\ollama.exe") is False
    assert ollama._spawn_env(r"C:\Program Files\Ollama\ollama.exe") is None


def test_data_root_falls_back_when_configured_dir_unusable(tmp_path, monkeypatch):
    rt = tmp_path / "rt"
    bad = tmp_path / "readonly"
    monkeypatch.setenv("OLLAMA_SUBTITLE_ROOT", str(rt))
    settings.set_data_dir(str(bad))

    real = storage.is_writable_dir

    def fake(path):
        if os.path.normcase(os.path.abspath(path)) == os.path.normcase(str(bad)):
            return False, "permission denied"
        return real(path)

    monkeypatch.setattr(storage, "is_writable_dir", fake)
    assert storage.data_root() == str(rt)


def test_settings_ignores_corrupt_file(tmp_path, monkeypatch):
    rt = tmp_path / "rt3"
    monkeypatch.setenv("OLLAMA_SUBTITLE_ROOT", str(rt))
    os.makedirs(os.path.join(str(rt), "config"), exist_ok=True)
    with open(os.path.join(str(rt), "config", "settings.json"), "w", encoding="utf-8") as fh:
        fh.write("{not json")
    assert settings.load() == {}
    assert settings.data_dir_setting() == ""
    assert storage.data_root() == str(rt)

def test_restart_portable_returns_none_when_port_busy(tmp_path, monkeypatch):
    monkeypatch.setenv("OLLAMA_SUBTITLE_ROOT", str(tmp_path / "rt"))
    monkeypatch.setattr(ollama, "find_cli", lambda: None)
    monkeypatch.setattr(ollama, "_wait_offline", lambda seconds: False)
    assert ollama.restart_portable(timeout=1) is None


# --------------------------- embed（字幕合并到视频） --------------------------- #
import pytest

from app.core import embed


def test_parse_srt_handles_bom_crlf_and_multiline():
    text = ("\ufeff1\r\n00:00:00,300 --> 00:00:01,100\r\n你好，世界\r\nHello, world\r\n\r\n"
            "2\r\n00:00:01,200 --> 00:00:02,250\r\n第二句\r\n第三行\r\n")
    cues = embed.parse_srt(text)
    assert len(cues) == 2
    assert cues[0] == (300, 1100, "你好，世界\\NHello, world")
    assert cues[1] == (1200, 2250, "第二句\\N第三行")


def test_parse_srt_ignores_invalid_blocks():
    text = ("garbage\n\n"
            "1\n00:00:02,000 --> 00:00:01,000\n倒置时间\n\n"   # 结束早于开始
            "2\n00:00:01,000 --> 00:00:02,000\n")               # 没有文本
    assert embed.parse_srt(text) == []
    assert embed.parse_srt("") == []


def test_subtitle_tracks_titles_language_and_fallback(tmp_path):
    main = tmp_path / "v.zh.srt"
    main.write_text("1\n00:00:00,000 --> 00:00:01,000\n中文\n原文\n", encoding="utf-8-sig")
    orig = tmp_path / "v.orig.srt"
    orig.write_text("1\n00:00:00,000 --> 00:00:01,000\n原文\n", encoding="utf-8-sig")

    tracks = embed.subtitle_tracks(str(main), str(orig), bilingual=True, source_lang="ja")
    assert [t[0] for t in tracks] == ["中文（双语）", "原文"]
    assert [t[1] for t in tracks] == ["zho", "jpn"]
    assert tracks[0][2] == [(0, 1000, "中文\\N原文")]

    single = embed.subtitle_tracks(str(main), str(orig), bilingual=False, source_lang=None)
    assert single[0][0] == "中文"
    assert single[1][1] == "und"

    assert embed.subtitle_tracks(str(tmp_path / "missing.srt"), "", True) == []


def test_final_video_path(tmp_path):
    # mp4 等其它容器：写入后变成同目录同名的 .mkv（原文件随后删除）
    assert embed.final_video_path(str(tmp_path / "电影.mp4")) == os.path.join(str(tmp_path), "电影.mkv")
    # mkv：原地替换，路径不变
    mkv = str(tmp_path / "电影.mkv")
    assert embed.final_video_path(mkv) == os.path.abspath(mkv)


def _make_tiny_video(path):
    av = pytest.importorskip("av")
    container_format = "mp4" if str(path).lower().endswith(".mp4") else "matroska"
    with av.open(str(path), "w", format=container_format) as out:
        stream = out.add_stream("mpeg4", rate=5)
        stream.width, stream.height, stream.pix_fmt = 64, 48, "yuv420p"
        for i in range(5):  # 1 秒
            frame = av.VideoFrame(64, 48, "yuv420p")
            for plane in frame.planes:
                plane.update(bytes([120 + i * 5]) * plane.buffer_size)
            frame.pts = i
            for packet in stream.encode(frame):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)


def test_mux_subtitles_embeds_two_switchable_tracks(tmp_path):
    av = pytest.importorskip("av")
    src = tmp_path / "movie.mkv"
    _make_tiny_video(src)

    main = tmp_path / "movie.zh.srt"
    main.write_text("1\n00:00:00,300 --> 00:00:00,700\n你好\nHello\n\n"
                    "2\n00:00:00,800 --> 00:00:00,950\n再见\nBye\n", encoding="utf-8-sig")
    orig = tmp_path / "movie.orig.srt"
    orig.write_text("1\n00:00:00,300 --> 00:00:00,700\nHello\n\n"
                    "2\n00:00:00,800 --> 00:00:00,950\nBye\n", encoding="utf-8-sig")
    tracks = embed.subtitle_tracks(str(main), str(orig), bilingual=True, source_lang="en")
    out_path = str(tmp_path / "merged.mkv")

    seen = []
    result = embed.mux_subtitles(str(src), tracks, out_path, progress=seen.append)
    assert result == out_path and os.path.isfile(out_path)
    assert seen and seen[-1] == 1.0
    # 原视频未被改动，也不应残留临时文件
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.endswith(".part")) == []

    with av.open(out_path) as container:
        assert container.format.name.startswith("matroska")
        kinds = [s.type for s in container.streams]
        assert kinds.count("video") == 1
        subs = [s for s in container.streams if s.type == "subtitle"]
        assert [s.metadata.get("title") for s in subs] == ["中文（双语）", "原文"]
        assert [s.language for s in subs] == ["zho", "eng"]
        # 关键：中文轨必须是默认字幕轨（播放器打开即显示），原文轨不默认；视频轨也要保留默认标记
        assert [int(s.disposition) & 1 for s in subs] == [1, 0]
        video_stream = next(s for s in container.streams if s.type == "video")
        assert int(video_stream.disposition) & 1 == 1

        pts_by_stream = {}
        for packet in container.demux():
            if packet.stream.type == "subtitle" and packet.size:
                pts_by_stream.setdefault(packet.stream.index, []).append(packet.pts)
        assert len(pts_by_stream) == 2
        for pts_list in pts_by_stream.values():
            assert len(pts_list) == 2
            assert abs(pts_list[0] - 300) <= 60 and abs(pts_list[1] - 800) <= 60

    # 对合并结果再合并一次：同名轨应被替换而不是重复堆积
    again = embed.mux_subtitles(str(out_path), tracks, str(tmp_path / "again.mkv"))
    with av.open(again) as container:
        subs2 = [s for s in container.streams if s.type == "subtitle"]
        assert [s.metadata.get("title") for s in subs2] == ["中文（双语）", "原文"]
        assert [int(s.disposition) & 1 for s in subs2] == [1, 0]


def test_mux_subtitles_cancel_removes_partial(tmp_path):
    pytest.importorskip("av")
    src = tmp_path / "c.mkv"
    _make_tiny_video(src)
    cues = [(0, 500, "一"), (600, 900, "二")]
    out = tmp_path / "out.mkv"
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        return calls["n"] > 2

    with pytest.raises(Exception) as info:
        embed.mux_subtitles(str(src), [("中文", "zho", cues)], str(out), cancelled=cancel)
    from app.core.errors import CancelledError
    assert isinstance(info.value, CancelledError)
    assert not out.exists()
    assert [p.name for p in tmp_path.iterdir() if p.name.endswith(".part")] == []


def test_merge_into_video_replaces_mkv_in_place_without_copy(tmp_path):
    av = pytest.importorskip("av")
    src = tmp_path / "movie.mkv"
    _make_tiny_video(src)
    cues = [(300, 700, "你好\\NHello"), (800, 950, "再见\\NBye")]
    tracks = [("中文（双语）", "zho", cues), ("原文", "eng", [(300, 700, "Hello"), (800, 950, "Bye")])]

    result = embed.merge_into_video(str(src), tracks)

    assert result == str(src)  # mkv 原地替换
    assert sorted(p.name for p in tmp_path.iterdir()) == ["movie.mkv"]  # 不生成副本、不留临时文件
    with av.open(str(src)) as container:
        subs = [s for s in container.streams if s.type == "subtitle"]
        assert [s.metadata.get("title") for s in subs] == ["中文（双语）", "原文"]
        assert [int(s.disposition) & 1 for s in subs] == [1, 0]


def test_merge_into_video_mp4_becomes_mkv_and_removes_original(tmp_path):
    av = pytest.importorskip("av")
    src = tmp_path / "电影.mp4"
    _make_tiny_video(src)
    cues = [(300, 700, "你好\\NHello"), (800, 950, "再见\\NBye")]
    tracks = [("中文（双语）", "zho", cues)]

    result = embed.merge_into_video(str(src), tracks)

    assert result == str(tmp_path / "电影.mkv")
    assert os.path.isfile(result)
    assert not src.exists()  # 原 mp4 已删除，不保留副本
    assert sorted(p.name for p in tmp_path.iterdir()) == ["电影.mkv"]
    with av.open(result) as container:
        subs = [s for s in container.streams if s.type == "subtitle"]
        assert len(subs) == 1 and int(subs[0].disposition) & 1 == 1


def test_merge_into_video_cancel_leaves_original_untouched(tmp_path):
    pytest.importorskip("av")
    src = tmp_path / "keep.mkv"
    _make_tiny_video(src)
    before = src.read_bytes()
    cues = [(0, 500, "一"), (600, 900, "二")]
    calls = {"n": 0}

    def cancel():
        calls["n"] += 1
        return calls["n"] > 2

    with pytest.raises(Exception) as info:
        embed.merge_into_video(str(src), [("中文", "zho", cues)], cancelled=cancel)
    from app.core.errors import CancelledError
    assert isinstance(info.value, CancelledError)
    assert src.read_bytes() == before  # 原视频一个字节都没动
    assert sorted(p.name for p in tmp_path.iterdir()) == ["keep.mkv"]
