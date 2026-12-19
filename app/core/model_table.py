"""本地模型元数据与显存预算估算。

所有 weights_mb / layers / kv_heads / head_dim 都是按 Ollama 默认 Q4_K_M 量化
给出的工程估算值，实际加载占用会因量化方式、上下文长度与运行时版本略有差异。
"""

import math

# 顺序无关；推荐时会按参数量从大到小挑选"装得下"的最强模型。
# think=True 的模型（qwen3 系列）调用时会传 think=False 关闭思考模式。
# uncensored：同架构、同参数规模的社区去审查（abliterated）镜像，显存预算沿用标准版估算。
# 镜像 tag 已按 Ollama 库实际存在的仓库核对（2026-12）。
MODELS = [
    {"tag": "qwen3:32b",   "uncensored": "huihui_ai/qwen3-abliterated:32b",       "params": 32.0, "weights_mb": 20480, "layers": 64, "kv_heads": 8, "head_dim": 128, "think": True,  "note": "质量最高，需 24GB 级以上显存"},
    {"tag": "qwen2.5:14b", "uncensored": "huihui_ai/qwen2.5-abliterate:14b",      "params": 14.8, "weights_mb": 9000,  "layers": 48, "kv_heads": 8, "head_dim": 128, "think": False, "note": "翻译稳、中文自然，12GB 档首选"},
    {"tag": "qwen3:14b",   "uncensored": "huihui_ai/qwen3-abliterated:14b",       "params": 14.8, "weights_mb": 9300,  "layers": 40, "kv_heads": 8, "head_dim": 128, "think": True,  "note": "质量高，略慢"},
    {"tag": "qwen3:8b",    "uncensored": "huihui_ai/qwen3-abliterated:8b",        "params": 8.2,  "weights_mb": 5200,  "layers": 36, "kv_heads": 8, "head_dim": 128, "think": True,  "note": "8GB 显存档可用"},
    {"tag": "llama3.1:8b", "uncensored": "mannix/llama3.1-8b-abliterated:q4_k_m", "params": 8.0,  "weights_mb": 4900,  "layers": 32, "kv_heads": 8, "head_dim": 128, "think": False, "note": "英文片表现均衡"},
    {"tag": "qwen2.5:7b",  "uncensored": "huihui_ai/qwen2.5-abliterate:7b",       "params": 7.6,  "weights_mb": 4700,  "layers": 28, "kv_heads": 4, "head_dim": 128, "think": False, "note": "8GB 档首选，速度快"},
    {"tag": "llama3.2:3b", "uncensored": "huihui_ai/llama3.2-abliterate:3b",      "uncensored_weights_mb": 2200, "params": 3.2,  "weights_mb": 2000,  "layers": 28, "kv_heads": 8, "head_dim": 128, "think": False, "note": "小显存备选"},
    {"tag": "qwen2.5:1.5b", "uncensored": "huihui_ai/qwen2.5-abliterate:1.5b",    "params": 1.5, "weights_mb": 1000,  "layers": 28, "kv_heads": 2, "head_dim": 128, "think": False, "note": "极小模型，仅试译"},
    {"tag": "llama3.2:1b",  "uncensored": "huihui_ai/llama3.2-abliterate:1b",     "params": 1.0, "weights_mb": 1300,  "layers": 16, "kv_heads": 8, "head_dim": 64,  "think": False, "note": "极小模型，仅试译"},
]

CTX_OPTIONS = (8192, 4096)


def with_variant(model, uncensored=False):
    """返回模型的展示/执行副本；uncensored=True 时换成同规格无审查镜像。

    无审查镜像没有单独估算权重， budgets 与标准版一致；保留 base_tag 便于回选与缓存说明。
    """
    out = dict(model)
    if uncensored and model.get("uncensored"):
        out["base_tag"] = model["tag"]
        out["tag"] = model["uncensored"]
        out["uncensored"] = True
        if model.get("uncensored_weights_mb"):
            out["weights_mb"] = int(model["uncensored_weights_mb"])
    else:
        out["uncensored"] = False
    return out


def kv_mb(model, ctx, bytes_per_elem=2):
    """KV Cache 占用（MB）：layers × 2(K/V) × kv_heads × head_dim × 字节 × ctx。"""
    total_bytes = model["layers"] * 2 * model["kv_heads"] * model["head_dim"] * bytes_per_elem * ctx
    return total_bytes / (1024 * 1024)


def need_mb(model, ctx):
    """模型在给定上下文下的显存需求估算（MB）。"""
    weights = math.ceil(model["weights_mb"] * 1.05)
    return weights + math.ceil(kv_mb(model, ctx)) + 384  # 384MB 计算缓冲/图开销


def plan_model(model, available_mb):
    """在可用显存档位下为模型选最大可行上下文。

    返回 dict(mode, ctx, need_mb) 或 None。
    mode: gpu_only（整模型驻留显存）或 mixed（部分层卸载到内存，速度明显变慢）。
    """
    if available_mb <= 0:
        return None
    limit = available_mb * 0.97
    for ctx in CTX_OPTIONS:
        need = need_mb(model, ctx)
        if need <= limit:
            return {"mode": "gpu_only", "ctx": ctx, "need_mb": need}
    # 混合模式：至少 55% 权重能驻留，否则视为装不下
    if model["weights_mb"] * 0.55 <= available_mb:
        ctx = 4096
        return {"mode": "mixed", "ctx": ctx, "need_mb": need_mb(model, ctx)}
    return None


def recommend(available_mb):
    """返回可行模型列表（首个即推荐）。

    优先返回能整模型驻留显存（gpu_only）的模型；仅当没有任何模型能整驻留时，
    才回退给出"混合模式"（部分层卸载到内存）的候选。列表按参数量降序。
    """
    ordered = sorted(MODELS, key=lambda m: (-m["params"], m["weights_mb"]))
    gpu_only, mixed = [], []
    for model in ordered:
        plan = plan_model(model, available_mb)
        if not plan:
            continue
        item = dict(model)
        item.update(plan)
        (gpu_only if plan["mode"] == "gpu_only" else mixed).append(item)
    return gpu_only if gpu_only else mixed
