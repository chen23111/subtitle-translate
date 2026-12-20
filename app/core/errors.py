"""自定义异常：让流水线各阶段的失败可以被 GUI 明确区分与展示。"""


class SubtitleError(Exception):
    """所有业务错误的基类。"""


class OllamaError(SubtitleError):
    """Ollama 服务或模型调用失败。"""


class PipelineError(SubtitleError):
    """流水线阶段失败（带用户可读的原因）。"""


class CancelledError(SubtitleError):
    """用户取消了任务。"""


class EmbedError(SubtitleError):
    """把字幕合并进视频失败。"""
