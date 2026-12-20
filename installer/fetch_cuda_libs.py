"""准备安装包内置的 cuBLAS 12 运行库（cublas64_12.dll / cublasLt64_12.dll）。

faster-whisper 的 CUDA 后端（CTranslate2）在 Windows 上需要 NVIDIA cuBLAS 12 的这两个 DLL；
官方 CUDA 安装包体积很大，这里直接从 PyPI 的 nvidia-cublas-cu12 wheel 里取出这两个文件，
供 scripts/build_setup.py 打成 cuda.zip 嵌入 Setup 安装程序（安装时释放到 runtime\\tools\\cuda\\bin）。

用法（在项目根目录执行）：
    python installer/fetch_cuda_libs.py
    python installer/fetch_cuda_libs.py --zip installer/_cuda_cache/cuda.zip

说明：DLL 约 750 MB，解出的缓存目录 installer/_cuda_cache/ 已在 .gitignore 中，
不要提交到 Git 仓库（单文件也超过 GitHub 的 100 MB 限制）；构建机本地保留一份即可复用。
"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

DEFAULT_VERSION = "12.9.2.10"
DEFAULT_MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"
WANTED = ("cublas64_12.dll", "cublasLt64_12.dll")
ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DEST = ROOT / "installer" / "_cuda_cache"


def fetch(version=DEFAULT_VERSION, mirror=DEFAULT_MIRROR, dest=DEFAULT_DEST, force=False):
    """确保 dest 目录里有需要的两个 DLL；缺失或 force 时从 PyPI 下载 wheel 并提取。返回 DLL 路径列表。"""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    if all((dest / name).is_file() for name in WANTED) and not force:
        print("已存在 CUDA 运行库缓存：%s" % dest)
        return [dest / name for name in WANTED]

    with tempfile.TemporaryDirectory(prefix="cublas_dl_") as tmp:
        cmd = [
            sys.executable, "-m", "pip", "download", "--no-deps", "--only-binary=:all:",
            "nvidia-cublas-cu12==%s" % version, "-d", tmp, "-i", mirror, "--progress-bar", "off",
        ]
        print("下载 nvidia-cublas-cu12==%s（约 550 MB，来自 %s）…" % (version, mirror), flush=True)
        subprocess.run(cmd, check=True)
        wheels = sorted(Path(tmp).glob("nvidia_cublas_cu12-*.whl"))
        if not wheels:
            raise SystemExit("未找到已下载的 nvidia-cublas-cu12 wheel")
        wanted_lower = {name.lower(): name for name in WANTED}
        with zipfile.ZipFile(wheels[0]) as zf:
            for member in zf.namelist():
                base = os.path.basename(member)
                target_name = wanted_lower.get(base.lower())
                if not target_name or not member.lower().endswith(".dll"):
                    continue
                out_path = dest / target_name
                with zf.open(member) as src, open(out_path, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                print("  提取 %s（%d 字节）" % (target_name, out_path.stat().st_size))

    missing = [name for name in WANTED if not (dest / name).is_file()]
    if missing:
        raise SystemExit("缺少 DLL：%s" % ", ".join(missing))
    return [dest / name for name in WANTED]


def make_zip(files, zip_path):
    """把 DLL 平铺打进一个 zip（Setup 里 --add-data 用），返回 zip 路径。"""
    zip_path = Path(zip_path)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in files:
            zf.write(path, Path(path).name)
    print("已生成 %s（%.1f MB）" % (zip_path, zip_path.stat().st_size / 1024 / 1024))
    return zip_path


def main(argv=None):
    parser = argparse.ArgumentParser(description="准备并打包 cuBLAS 12 运行库（cublas64_12.dll / cublasLt64_12.dll）")
    parser.add_argument("--version", default=DEFAULT_VERSION, help="nvidia-cublas-cu12 版本（默认 %s）" % DEFAULT_VERSION)
    parser.add_argument("--mirror", default=DEFAULT_MIRROR, help="pip 镜像源")
    parser.add_argument("--dest", default=str(DEFAULT_DEST), help="DLL 缓存目录（默认 installer/_cuda_cache）")
    parser.add_argument("--zip", dest="zip_path", default=None, help="同时生成 cuda.zip 到指定路径")
    parser.add_argument("--force", action="store_true", help="忽略已有缓存，重新下载提取")
    args = parser.parse_args(argv)

    files = fetch(args.version, args.mirror, Path(args.dest), force=args.force)
    for path in files:
        print("  %s  %.1f MB" % (path, path.stat().st_size / 1024 / 1024))
    if args.zip_path:
        make_zip(files, args.zip_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
