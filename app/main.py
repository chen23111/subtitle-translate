"""程序入口：默认启动桌面界面；`--asr-worker <job.json>` 为内部语音识别子进程模式。"""

import os
import sys


def _bootstrap():
    if not getattr(sys, "frozen", False):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if root not in sys.path:
            sys.path.insert(0, root)


def main(argv=None):
    _bootstrap()
    args = list(sys.argv[1:] if argv is None else argv)
    if "--asr-worker" in args:
        index = args.index("--asr-worker")
        if index + 1 >= len(args):
            return 2
        from app.core.asr_worker import run_worker
        return run_worker(args[index + 1])
    from app.ui import launch
    launch()
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
