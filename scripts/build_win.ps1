# 可选：把桌面应用打包成 Windows 目录版（当前交付未执行）
# 用法：在项目根目录执行  .\scripts\build_win.ps1
$ErrorActionPreference = "Stop"
Set-Location (Split-Path -Parent $PSScriptRoot)

python -m PyInstaller --noconfirm --clean --onedir --windowed `
  --name SubtitleTranslate `
  --collect-all faster_whisper `
  --collect-all ctranslate2 `
  --collect-all onnxruntime `
  --collect-all av `
  --collect-all tokenizers `
  --collect-all huggingface_hub `
  app/main.py

Write-Host "构建完成：dist\\SubtitleTranslate\\SubtitleTranslate.exe"
Write-Host "注意：faster-whisper 的 CUDA 后端需要 cuBLAS 12 / cuDNN 9 的 DLL，请放到 dist\\SubtitleTranslate\\runtime\\tools\\cuda\\bin\\ 或系统 PATH。"
