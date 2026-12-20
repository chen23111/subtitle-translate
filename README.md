# Subtitle Translate · 本地电影字幕工作台（Windows 桌面版）· v1.2.2

把电影文件直接拖进窗口 → 自动分析本机显卡并推荐合适的本地模型 → 语音识别 → Ollama 本地翻译 → 生成中文字幕。
纯桌面界面（Tkinter），**没有命令行参数**；源语言支持 **英语 / 日语**（可自动检测），目标语言固定为 **简体中文**。

## 版本区别

| 版本 | 无审查版本模型（abliterated 社区镜像） | 说明 |
|---|---|---|
| **v1.0.1** | ❌ 不含 | 仅提供标准版模型（`qwen2.5` / `qwen3` / `llama3.1` / `llama3.2`），含「更改下载位置」 |
| **v1.2.2**（本版本） | ✅ 含（默认不勾选） | 「字幕写入视频」**不再生成副本**：把字幕直接写入原视频并替换原文件（`.mkv` 原地替换；MP4 等转为同目录同名 `.mkv` 后删除原文件）；其余同 v1.2.1 |
| v1.2.1 | ✅ 含（默认不勾选） | 修复默认字幕轨标记（打开即自动显示中文字幕，原文轨可在字幕菜单切换）；Setup 安装包内置 cuBLAS 12 GPU 加速库，CUDA 语音识别开箱可用 |
| v1.2.0 | ✅ 含（默认不勾选） | 在 v1.1.4 基础上新增「字幕合并到视频」：一键把中文（双语）与原文两个 SRT 作为可切换的软字幕轨嵌入原视频副本（`.mkv`，不重编码，原视频不改动）；其余同 v1.1.4 |
| v1.1.4 | ✅ 含（默认不勾选） | 无审查版：含「无审查版本」开关、社区镜像映射与镜像拉取体积校准、「更改下载位置」、PyAV 兼容修复；提供 Setup 安装包（程序装到 C 盘 / D 盘，桌面只放快捷方式） |

> v1.2.2 基于 v1.2.1：**字幕写入视频时不再生成副本文件**——字幕直接写入原视频并替换原文件（`.mkv` 原地替换；MP4 等其它容器写入为同目录同名的 `.mkv` 后删除原文件）；
> 写入前会弹窗确认，取消或失败不会改动原视频。v1.2.1 的修复全部沿用：中文（双语）为默认字幕轨、原文轨可在字幕菜单切换、Setup 内置 cuBLAS 12。
> 旧版 v1.0.0 / v1.1.0 已不再提供。

![界面截图](docs/screenshot.png)

勾选「无审查版本」后，模型会自动换成同规格的社区 abliterated 镜像（显存预算不变）：

![无审查版本](docs/uncensored.png)

首次启动未检测到 Ollama 时自动弹出的一键安装向导：

![Ollama 一键安装向导](docs/wizard.png)

> 截图用内置演示数据（`OLLAMA_SUBTITLE_MOCK=1`）渲染，用于展示布局。

---

## 功能

- **① 本机分析**：启动即检测独立显卡（Windows DXGI）、专用显存、可用显存预算、系统内存与推理后端；没有独显直接提示不支持。
- **推荐本地模型**：按"可用显存 −512MB 预留"计算每个候选模型在 Q4 量化 + KV 缓存 + 计算缓冲下的显存需求，挑出装得下的最强模型，并允许下拉改选。
- **可切换无审查版本**：模型区勾选「无审查版本（abliterated）」后，候选模型会换成同规格、同显存预算的社区去审查镜像，
  减少台词含粗口 / 成人内容时的拒译或说教（模型来自 Ollama 社区而非官方，拉取与长期可下载性取决于社区仓库）：

  | 标准版 | 无审查镜像 |
  |---|---|
  | `qwen2.5:14b` / `7b` / `1.5b` | `huihui_ai/qwen2.5-abliterate:14b` / `:7b` / `:1.5b` |
  | `qwen3:32b` / `14b` / `8b` | `huihui_ai/qwen3-abliterated:32b` / `:14b` / `:8b`（同样自动关闭思考模式） |
  | `llama3.1:8b` | `mannix/llama3.1-8b-abliterated:q4_k_m` |
  | `llama3.2:3b` / `1b` | `huihui_ai/llama3.2-abliterate:3b` / `:1b` |

  切换只替换模型标签，显存需求、上下文档位与推荐顺序不变；切换后「拉取模型」与「生成字幕」都会使用镜像 tag。
  若某个镜像已下架，取消勾选即可回到标准版，或在候选里换一档。
  `llama3.2-abliterate:3b` 实测约 2.2 GB，已按实测值修正预算；其余镜像与标准版同规格估算。
  镜像为社区维护、非官方，tag 固定到具体量化（不用 `:latest`），避免上游改默认权重。
- **Ollama 一键启用**：首次启动若未检测到 Ollama，会弹出「启用本地 Ollama」向导：一键从官方源下载 Windows 版
  （约 1.8 GB，断点续传）→ 解压到 `<下载位置>\tools\ollama` → 校验 `ollama.exe --version` → 启动本地服务。
  不需要管理员权限、不写系统目录；模型文件固定存放在 `<下载位置>\models\ollama`（默认下载位置即 `runtime`）。
  网络访问不了官方源时，可点「选择本地安装包…」使用已下载的 `ollama-windows-amd64.zip`。
- **模型管理**：显示是否已安装；未安装可点「拉取模型」（带百分比进度），或直接点「生成字幕」时询问后自动下载。
  每次拉取成功后记录实际体积、摘要与量化级别到 `runtime\config\pulled_models.json`，后续按实测体积校准显存预算；
  同一 tag 体积变化超过 10% 会打印 `[警告]`，提示上游可能换了权重或量化。
- **可更换下载位置**：底栏「更改下载位置…」可选择其他磁盘目录保存下载内容——
  Ollama 模型（`models\ollama`）、语音识别权重（`models\asr`）、Ollama 安装包与便携程序（`downloads`、`tools\ollama`）。
  设置保存在 `runtime\config\settings.json`，底栏显示当前「下载至」路径；更换后**已下载的旧文件不会自动迁移**。
  使用一键安装的便携 Ollama 时，更换位置后会自动重启服务让新模型目录生效；
  若用的是系统安装的 Ollama，其模型目录由 Ollama 自身管理不受影响（语音识别权重与安装包仍用新位置）。
- **拖入电影生成字幕**：把 `mp4 / mkv / mov / avi / webm …` 拖到虚线区域（或点击选择），选源语言后点「生成字幕」。
- **英语 / 日语 → 简体中文**：识别模型可选 `自动 / large-v3 / medium / small`；可选输出双语字幕（原文 + 中文）。
- **显存串行**：语音识别在独立子进程里跑 faster-whisper，进程退出即归还显存；翻译阶段再交给 Ollama，避免两边抢显存。翻译前会先卸载 Ollama 常驻模型。
- **可见降级**：CUDA 不可用、非 NVIDIA 显卡等情况会在日志里明确打出 `[降级]`，并自动退回 CPU 识别（速度变慢但可用）。
- **稳健性**：输出前检查同名文件并询问是否覆盖；写入采用临时文件原子替换；生成后用校验器检查字幕序号、时间码、空行与重叠。
- **字幕写入视频（一键导入原视频，不生成副本）**：字幕生成完成后，底栏「字幕写入视频」按钮会亮起。
  点一下即可把 `<视频名>.zh.srt`（中文/双语）与 `<视频名>.orig.srt`（原文）作为**两条可切换的软字幕轨**直接写入原视频：
  - 视频、音频流**直接复制，不重新编码**（画质无损、速度只受磁盘读写限制）；
  - **不生成副本视频**：原视频是 `.mkv` 时先写临时文件、校验无误后原地替换；是 `MP4 / MOV / AVI …` 时写入同目录同名的 `<原名>.mkv` 后删除原文件
    （扩展名从 `.mp4` 变为 `.mkv`，音视频内容不变，只是多了字幕轨）；
  - 点击后先弹窗确认（会覆盖原文件、无法恢复）；写入中点「取消」或中途失败，只会清理临时文件，**原视频保持原样**；
  - 「中文（双语）」轨已标为**默认字幕轨**：PotPlayer / VLC / MPV 等播放器打开即自动显示；「原文」轨不默认，可在「字幕」菜单切换或关闭字幕；
    Windows 11 自带「媒体播放器」对 MKV 内嵌字幕不保证自动显示，若没看到字幕可在它的字幕菜单里选「中文（双语）」（或改用 PotPlayer / VLC / MPV）；
  - 原视频若已内嵌其他字幕轨会一并保留；重复写入时同名轨会被替换而不会重复堆积；生成的 `.zh.srt` / `.orig.srt` 外挂字幕仍保留在同目录。

## 环境要求

- Windows 10 2004 (19041) / Windows 11，x64
- **独立显卡**（NVIDIA 完整支持；AMD / Intel Arc 可运行但语音识别走 CPU，属实验支持）
- 建议 12GB 内存以上；6–8GB 显存可流畅使用 7B 级模型
- Ollama：可选。没有安装也行——首次启动时向导会一键下载官方 Windows 版到 `runtime\tools\ollama` 并启动；
  已安装过 Ollama（含官方安装版）则直接复用，未启动时程序会尝试用 `ollama serve` 拉起
- Python 3.11 或 3.12（仅从源码运行时需要；普通用户直接下载 Release 的 Setup 安装包即可，无需安装 Python）

## 安装包安装（推荐普通用户）

1. 下载 Release 里的 `subtitle-translate-v1.2.2-win64-setup.exe` 并双击运行。
2. 选择安装位置：默认 `D:\SubtitleTranslate`（没有 D 盘或不可写时自动改为 `C:\Users\<用户名>\Apps\SubtitleTranslate`）；也可以点「浏览…」自行选 C 盘或 D 盘下的目录。
3. 点「开始安装」：安装程序会把完整的程序文件释放到所选目录（同时把内置的 **cuBLAS 12 GPU 加速库**释放到 `runtime\tools\cuda\bin`，供 CUDA 语音识别使用），并在桌面创建 `Subtitle Translate` 快捷方式（同时创建开始菜单快捷方式）。**桌面只会有这一个快捷方式，程序文件夹不会放在桌面上。**
4. 以后直接双击桌面上的 `Subtitle Translate` 图标启动。
5. 安装完成后，最初下载的 Setup 安装包可以删除；程序的模型 / 权重 / 日志默认在安装目录的 `runtime\` 下，也可在程序底栏用「更改下载位置…」改到其他磁盘。

## 快速开始

```powershell
cd subtitle-translate
py -3.11 -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python app/main.py
```

### 一键安装（Windows，推荐）

也可以不手动敲上面的命令，在项目根目录执行：

```powershell
python scripts\install_windows.py
```

脚本会依次完成：创建 `.venv` → 安装依赖 → 用 PyInstaller 生成带图标的本地启动器 `Subtitle Translate.exe` → 在桌面创建 `Subtitle Translate.lnk` 快捷方式（图标为 `docs\app.ico`）；之后双击桌面上的「Subtitle Translate」即可启动。可选参数：

- `--mirror https://pypi.tuna.tsinghua.edu.cn/simple`：指定 pip 镜像源（大陆网络推荐）
- `--no-exe`：不生成启动器 exe，快捷方式直接指向 `.venv\Scripts\pythonw.exe`
- `--no-shortcut`：只安装环境，不创建快捷方式

如果已经有环境、只想重建快捷方式：

```powershell
.venv\Scripts\python.exe scripts\create_shortcut.py --root .
```

> 说明：`Subtitle Translate.exe` 只是本机的启动器（单文件，约 7 MB），用于让快捷方式像普通应用一样指向一个带图标的 exe；它不会提交到仓库，发布页的源码包也不包含它。

首次生成字幕时会自动下载 faster-whisper 语音识别权重到 `runtime\models\asr\`（约 1.5–3 GB，需联网）。
国内网络较慢时可先设置镜像：

```powershell
set HF_ENDPOINT=https://hf-mirror.com
python app/main.py
```

## 使用步骤

1. 启动后等待「本机分析」完成：左上显示显卡与显存预算，右上显示推荐的本地模型（如 `qwen2.5:14b 需 10.4 GB · 上下文 4096`）。
   - 模型旁显示「本机已安装」即可直接使用；显示「未下载」可先点「拉取模型」。
   - 想换磁盘保存模型：点底栏 **更改下载位置…** 选择目录（如 `D:\SubtitleTranslateData`），底栏会显示新的「下载至」路径。
   - 需要减少拒译时勾选 **无审查版本（abliterated 社区镜像 · 非官方）**，下拉框会切换为同规格镜像（如 `huihui_ai/qwen2.5-abliterate:14b`）。
     若标准版已安装，切换时日志会提示镜像需另占一份磁盘。
2. 把电影文件拖进窗口（或点击虚线区选择文件）。
3. 选择 **源语言**（自动检测 / 英语 / 日语）、**语音识别模型**（默认自动）、是否 **双语字幕**。
4. 点击 **生成字幕**。进度条与日志会显示：下载模型 → 释放显存 → 语音识别 → 翻译 → 写入字幕。
5. 完成后弹出提示，可点「打开输出文件夹」。
6. 想把字幕直接嵌进视频：点底栏 **字幕写入视频** 并确认（会替换原文件，不生成副本）。
   - 原视频是 `.mkv`：文件名不变，字幕直接写进原文件；
   - 原视频是 `.mp4` 等：同目录生成同名 `.mkv` 并删除原文件。
   完成后播放该视频，在「字幕」菜单里切换 **中文（双语）** 或 **原文**，也可以关闭字幕。

### 输出文件

- `<视频名>.zh.srt`：最终字幕（勾选双语 = 原文行 + 中文行；不勾选 = 纯中文）
- `<视频名>.orig.srt`：识别出的原文
- 点「字幕写入视频」后：字幕直接写入原视频（不生成副本）——`.mkv` 原地替换，`.mp4` 等变为同名 `.mkv` 且原文件删除；含「中文（双语）」与「原文」两条可切换字幕轨
- 编码 UTF-8（带 BOM），写入视频所在目录

## 工作原理（简述）

```text
启动 → DXGI 检测独显 / 显存预算 / 内存 → 按预算推荐模型
拖入视频 → 连接/拉起 Ollama → 必要时拉取模型 → 卸载常驻模型
  → faster-whisper 子进程（CUDA float16，失败自动降级 CPU int8；退出即释放显存）
  → 按批（10 条/批）调用 Ollama /api/chat 翻译，带前 12 条「原文 → 译文」对照
  → 行式协议 [编号] 译文；格式不符时提醒重试 → JSON schema 兜底 → 批次减半 → 逐条
  → 时间轴清洗（去重叠/正时长）→ SRT 校验 → 原子写入
  → 卸载模型、清理临时目录
```

- **Ollama 安装位置**：一键安装包解压到 `runtime\tools\ollama\`，启动的 `ollama serve` 使用 `OLLAMA_MODELS=runtime\models\ollama`；若用户系统里已有 Ollama 在运行，则直接使用系统服务与它自己的模型目录。
- **推荐公式**：`need = weights × 1.05 + KV(ctx) + 384MB`，其中 `KV = layers × 2 × kv_heads × head_dim × 2B × ctx`；在 `gpu_only` 候选里按参数量取最大；没有可整驻留的模型时才给"混合（较慢）"候选。上下文在 `8192 / 4096` 中取装得下的最大值。
- **识别模型自动档**：NVIDIA GPU 用 `large-v3`；CPU 或非 NVIDIA 用 `medium`。显式选择时按所选执行。
- **翻译模型思考模式**：`qwen3` 系列（含 `huihui_ai/qwen3-abliterated` 镜像）自动传 `think: false`，避免思考内容污染字幕格式。
- **历史对照不带编号**（`(1) 原文 → 译文`），避免与字幕 `[编号]` 冲突。

## 常见问题

**日志出现 `[降级] CUDA 语音识别不可用…改用 CPU int8`**
faster-whisper 的 CUDA 后端需要 cuBLAS 12（`cublas64_12.dll`、`cublasLt64_12.dll`）。
Setup 安装包已**内置**这两个 DLL 并释放到 `runtime\tools\cuda\bin\`（程序会自动加进语音识别子进程的 PATH），正常安装无需处理；
从源码运行或手动删掉了该目录时，可执行 `python installer\fetch_cuda_libs.py` 自动下载并解出到 `installer\_cuda_cache\`，再把两个 DLL 复制到 `runtime\tools\cuda\bin\` 后重开程序；否则 CPU 识别可用但较慢（1 小时影片约 15–30 分钟）。

**Ollama 未启动 / 未检测到 Ollama**
界面「① 本机分析」下方会出现黄色提示条：未安装时点「一键安装 Ollama」打开向导（约 1.8 GB，支持断点续传）；已安装但服务没运行时点「启动 Ollama」即可，也可以点右上「重新检测」。
下载失败可在向导里点「选择本地安装包…」，选择自行下载的 `ollama-windows-amd64.zip`。若 Ollama 装在非默认端口，可设置环境变量 `OLLAMA_HOST_URL`。

**模型下载慢或失败**
模型来自 Ollama 官方源，与程序本身无关。可先在终端执行 `ollama pull qwen2.5:14b`，完成后点「重新检测」。

**想更换下载位置 / 模型太大占 C 盘**
点底栏「更改下载位置…」选到其他磁盘即可；模型、语音识别权重、Ollama 安装包都会保存到新位置，设置记录在 `runtime\config\settings.json`。
已下载的旧模型不会自动搬过去：可手动把旧目录下的 `models\` 移到新位置，或在新位置重新拉取。
如果提示「请重启 Ollama」，退出正在运行的 Ollama（含托盘图标）后重开软件即可让新模型目录生效。

**视频没有字幕输出 / 提示没有识别到语音**
确认视频包含音轨（不是纯画面），并尝试把「源语言」从自动检测改为具体的英语/日语。

**输出目录不可写**
程序会在开始前检测并提示；把视频移到可写目录（如 `D:\movies\`）后重试。

**运行目录**
`runtime\` 位于程序/项目目录下（放识别权重、临时文件、日志）；不可写时改用 `%LOCALAPPDATA%\SubtitleTranslate`。模型文件由 Ollama 自身目录管理。

## 开发与测试

```bash
pip install pytest
python -m pytest -q          # 39 个单元测试：推荐预算、SRT 清洗与校验、翻译解析与重试、历史格式、Ollama 一键安装解压、下载位置设置、字幕写入视频（原地替换/不生成副本/取消保护）
```

界面调试（不接真实 GPU / Ollama，用演示数据渲染）：

```powershell
set OLLAMA_SUBTITLE_MOCK=1
set OLLAMA_SUBTITLE_MOCK_VIDEO=D:\movies\demo.mkv
python app/main.py
```

## 打包 Setup 安装程序（含 cuBLAS 12）

Release 里的 `*-win64-setup.exe` 由以下步骤生成（Windows，项目 venv 内执行）：

```powershell
# 1) 先用 PyInstaller 构建 onedir 版（见 scripts/build_win.ps1 的收集参数），例如输出到 build\app\dist\SubtitleTranslate
# 2) 一键打包 Setup：自动生成 app.zip，并把 cuBLAS 12 运行库打成 cuda.zip 一并内置
python scripts\build_setup.py --app-dist build\app\dist\SubtitleTranslate `
    --name subtitle-translate-v1.3.0-win64-setup --out build\setup
# 产物：build\setup\dist\subtitle-translate-v1.3.0-win64-setup.exe
```

- `scripts\build_setup.py` 会调用 `installer\fetch_cuda_libs.py`：首次从 PyPI 镜像下载 `nvidia-cublas-cu12`（约 550 MB），
  只取出 `cublas64_12.dll`（约 98 MB）与 `cublasLt64_12.dll`（约 638 MB）缓存到 `installer\_cuda_cache\`，之后离线复用；
  加 `--skip-cuda` 可打不含 CUDA 库的小体积安装包。
- `installer\setup_gui.py` 安装时会把内置的 `cuda.zip` 解到 `<安装目录>\runtime\tools\cuda\bin\`（覆盖升级保留 `runtime\`，已有模型不受影响）；
  若安装包未内置 `cuda.zip`，安装程序照常工作，只是 CUDA 语音识别会降级 CPU 并给出 `[降级]` 提示。
- DLL 与缓存目录已列在 `.gitignore` 中，**不进 Git 仓库**（单文件超过 GitHub 100 MB 限制），只作为构建时产物打进 Setup。

## 项目结构

```text
app/
├─ main.py               入口（默认启动界面；--asr-worker 为内部语音识别子进程）
├─ ui.py                 Tkinter 界面与事件循环
├─ dnd.py                Windows 拖放（WM_DROPFILES，纯 ctypes）
└─ core/
   ├─ gpu.py             DXGI 独显检测 / 显存预算 / 内存
   ├─ model_table.py     模型元数据与推荐公式
   ├─ ollama.py          Ollama HTTP 客户端 + 自动拉起服务（便携版使用 runtime\models\ollama）
   ├─ ollama_setup.py    Ollama 一键安装：下载（断点续传）→ 解压 → 校验
   ├─ calibration.py     已拉取模型体积/摘要记录：显存预算校准、镜像漂移提示
   ├─ settings.py        用户设置（下载位置）：runtime\config\settings.json
   ├─ asr_worker.py      语音识别子进程（faster-whisper）
   ├─ translate.py       翻译提示词 / 解析 / 重试阶梯
   ├─ srt.py             时间轴清洗 / 折行 / SRT 生成与校验
   ├─ embed.py           字幕合并进视频（软字幕轨，remux 不重编码）
   ├─ pipeline.py        流水线编排（显存串行、降级、原子写入）
   ├─ storage.py         运行目录选择
   └─ errors.py          异常类型
installer/
├─ setup_gui.py         Setup 安装程序（Tkinter；内置 app.zip + 可选 cuda.zip）
└─ fetch_cuda_libs.py   下载并提取 cuBLAS 12 DLL 到 installer/_cuda_cache/（不入库）
scripts/
├─ build_win.ps1        可选的 PyInstaller onedir 打包脚本
├─ build_setup.py       把 onedir 产物 + cuBLAS 打成单文件 Setup
└─ install_windows.py   源码方式一键安装（建 .venv、装依赖、桌面快捷方式）
tests/test_core.py        单元测试
```

## 已知限制

- 自行构建：`scripts/build_win.ps1` 的 PyInstaller 参数构建 onedir，再用 `scripts/build_setup.py` 打成含 cuBLAS 的 Setup。
- 一次处理一个任务；任务中断后需重新开始（暂无断点续翻与翻译缓存）。
- 界面暂未提供术语音译表 / 片名背景信息输入。
- AMD / Intel 独显的 GPU 翻译依赖 Ollama Vulkan 支持，尚未实测，标注为实验。
- 屏幕文字识别模型（`large-v3` 约 3GB）下载依赖 HuggingFace 连通性。
