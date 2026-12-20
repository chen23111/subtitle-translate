"""把 PyInstaller 目录版（dist/SubtitleTranslate）打成单文件 Setup 安装程序。

相比手工命令，这个脚本多做两件事：
  1. 把 onedir 产物打成 app.zip（排除 runtime\\）；
  2. 把 cuBLAS 12 运行库（cublas64_12.dll / cublasLt64_12.dll）打成 cuda.zip 一并内置进 Setup，
     安装时释放到 <安装目录>\\runtime\\tools\\cuda\\bin，让 NVIDIA 显卡的 CUDA 语音识别开箱可用。

前置：
  - 先用 PyInstaller 构建 onedir 版程序（见 README 的打包说明）
  - 第一次打包前需联网让 installer/fetch_cuda_libs.py 下载一次 cuBLAS（缓存到 installer/_cuda_cache/，
    之后离线复用；不想内置 CUDA 库可加 --skip-cuda）

用法（在项目根目录、项目 venv 的 python 下执行）：
    python scripts/build_setup.py --app-dist build/app/dist/SubtitleTranslate \
        --name subtitle-translate-v1.3.0-win64-setup --out build/setup
产物：<out>/dist/<name>.exe
"""

import argparse
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def make_app_zip(app_dist, zip_path):
    app_dist = Path(app_dist)
    if not (app_dist / "SubtitleTranslate.exe").is_file():
        raise SystemExit("找不到 %s，请先构建 onedir 版程序" % (app_dist / "SubtitleTranslate.exe"))
    zip_path = Path(zip_path)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for root, dirs, files in os.walk(app_dist):
            dirs[:] = sorted(d for d in dirs if d != "runtime")
            for name in sorted(files):
                full = Path(root) / name
                zf.write(full, full.relative_to(app_dist).as_posix())
                count += 1
    print("app.zip: %d 个文件，%.1f MB -> %s" % (count, zip_path.stat().st_size / 1024 / 1024, zip_path))
    return zip_path


def make_cuda_zip(zip_path, mirror=None, version=None):
    cmd = [sys.executable, str(ROOT / "installer" / "fetch_cuda_libs.py"), "--zip", str(zip_path)]
    if mirror:
        cmd += ["--mirror", mirror]
    if version:
        cmd += ["--version", version]
    subprocess.run(cmd, check=True)
    return Path(zip_path)


def main(argv=None):
    parser = argparse.ArgumentParser(description="构建含 cuBLAS 12 的 Setup 安装程序")
    parser.add_argument("--app-dist", required=True, help="PyInstaller onedir 输出目录（含 SubtitleTranslate.exe）")
    parser.add_argument("--name", default="subtitle-translate-win64-setup", help="Setup exe 名称（不含 .exe）")
    parser.add_argument("--out", default=str(ROOT / "build" / "setup"), help="工作目录（放 app.zip / cuda.zip / 构建产物）")
    parser.add_argument("--icon", default=str(ROOT / "docs" / "app.ico"))
    parser.add_argument("--skip-cuda", action="store_true", help="不内置 cuBLAS（安装包体积小很多，但 CUDA 语音识别会降级 CPU）")
    parser.add_argument("--cuda-mirror", default=None)
    parser.add_argument("--cuda-version", default=None)
    args = parser.parse_args(argv)

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)

    app_zip = make_app_zip(args.app_dist, out / "app.zip")
    cuda_zip = None
    if not args.skip_cuda:
        cuda_zip = make_cuda_zip(out / "cuda.zip", mirror=args.cuda_mirror, version=args.cuda_version)

    # 安装程序源码复制到工作目录，避免 PyInstaller 把 .spec / build 写进仓库 installer/
    setup_src = out / "setup_gui.py"
    shutil.copy2(ROOT / "installer" / "setup_gui.py", setup_src)

    cmd = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", args.name, "--icon", args.icon,
        "--add-data", "%s%s." % (app_zip, os.pathsep),
    ]
    if cuda_zip:
        cmd += ["--add-data", "%s%s." % (cuda_zip, os.pathsep)]
    cmd += [
        "--hidden-import", "pylnk3",
        "--distpath", str(out / "dist"), "--workpath", str(out / "build"), "--specpath", str(out),
        str(setup_src),
    ]
    print("PyInstaller: " + " ".join(cmd))
    subprocess.run(cmd, check=True)

    exe = out / "dist" / (args.name + ".exe")
    if not exe.is_file():
        raise SystemExit("构建失败：未找到 %s" % exe)
    print("Setup 完成：%s（%.1f MB）" % (exe, exe.stat().st_size / 1024 / 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main())
