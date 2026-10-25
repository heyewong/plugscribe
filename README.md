# PlugScribe

> 插上录音设备，稿子自己出来。

PlugScribe 是一个面向普通录音设备的 AI 后处理工具。

当前公开测试版为 `0.1.0-beta.11`，覆盖 macOS Apple 芯片 / Intel 与 Windows x64。Windows 只提供 MiniMax 与私有 STT Hub 两种远程转录服务，不实现或打包本地 Whisper/CUDA；SwiftUI 改写继续暂停，NAS 上的 PlugScribe Hub 保留为远期方向。当前文档见 [`docs/product/README.md`](docs/product/README.md)，M1–M5 研发记录已归档。

它不要求用户购买新的 AI 录音笔，也不修改原有硬件。只要录音笔能够通过 USB、手机 OTG、蓝牙、Wi-Fi 或文件导出提供录音文件，PlugScribe 就负责把后面的流程自动完成：可靠导入、去重、转录、整理和输出，并证明哪些录音已经安全进入本地录音库。

## 项目本质

PlugScribe 不是另一个“上传音频、等待转录”的网站，也不只是一个 Whisper 图形界面。

它的本质是一个 **录音设备接入与 AI 后处理层**：

```text
普通录音设备
    ↓
自动接入与发现新录音
    ↓
可靠导入与处理队列
    ↓
语音转文字
    ↓
标题、摘要、重点、待办
    ↓
Markdown / TXT / Obsidian / 其他目标
    ↓
进入本地录音库并保留来源记录
```

## 要解决的问题

普通录音笔本身可以很好地完成“录音”，但录音结束后往往还要经历一串手动操作：

1. 把录音笔插入电脑。
2. 找到录音目录。
3. 复制或上传音频文件。
4. 打开转录网站或本地工具。
5. 等待转录完成。
6. 下载并整理结果文件。
7. 确认录音已经完整复制后，再由用户自行决定是否在设备上清理原文件。

这些步骤并不难，但每一次都要重复，最终让人放弃整理录音。

PlugScribe 的目标是把它压缩成：

> 插入设备，等待结果。

## 核心体验

### 1. 插入即发现

设备接入电脑或手机后，自动识别设备、录音目录和新增文件。

### 2. 自动等待文件完成

录音文件可能还在写入，PlugScribe 必须先确认文件大小和修改时间稳定，再开始处理，避免读取半个录音。

### 3. 自动转录

支持本地模型，也支持用户自行配置的云端或 OpenAI-compatible 服务。

默认优先考虑本地处理，让敏感的会议、访谈和个人记录不必离开设备。

### 4. 自动生成可用内容

不止输出逐字稿，还可以生成：

- 自动标题
- 摘要
- 关键观点
- 决定事项
- 待办事项
- 可搜索的 Markdown 笔记

### 5. 安全导入凭证

PlugScribe 会明确显示本次发现的录音是否都已经完整复制并通过哈希校验。录音一旦进入本地库，拔出设备或用户随后在设备/Finder 中自行删除原文件，都不影响库中的副本、转录和标题。

PlugScribe 对设备始终只读：

- 不提供删除设备录音按钮。
- 不移动、改名或自动清理设备文件。
- 只提供“可以断开”和“本次录音已安全导入”两种可验证状态。
- 设备上的删除或整理完全由用户自行操作。

本地录音库按内容哈希去重；设备反复插拔或同一录音出现在多台设备上，都不会重复转录。

## MVP 范围

第一版只解决一条最短闭环：

```text
macOS 电脑
    ↓
USB 大容量存储型录音笔
    ↓
发现新的 WAV / MP3 / M4A 文件
    ↓
复制到本地收件箱
    ↓
Whisper 转录
    ↓
生成带时间戳的 Markdown
    ↓
写入本地录音库，设备原件保持只读
```

第一版计划包含：

- USB 设备插入检测
- 录音目录配置与自动发现
- 新文件检测和去重
- 文件稳定性检查
- 后台处理队列
- 本地 Whisper / whisper.cpp 转录
- 可选的云端转录接口
- Markdown / TXT 输出
- 失败重试与断点恢复
- 本地录音库、设备来源记录与安全导入凭证
- 系统托盘或菜单栏状态提示

第一版暂不追求实时转录、复杂知识库、多人声纹识别和完整移动端产品。

## 未来扩展

PlugScribe 的总品牌不限定为 USB 录音笔。

- **PlugScribe Desktop**：电脑连接普通录音笔。
- **PlugScribe Mobile**：手机通过 USB-C / OTG 连接录音笔并直接处理。
- **PlugScribe Connect**：负责 USB、蓝牙、Wi-Fi、云端和本地文件接入。
- **PlugScribe AI**：负责转录、摘要、待办和知识整理。

未来可以支持：

- 手机直接连接录音笔
- 蓝牙或 Wi-Fi 同步
- 拖拽音频文件导入
- 按设备设置语言、模型和输出目录
- 中文专有名词词典
- 说话人识别
- 可点击时间戳与音频回放
- 输出到 Obsidian、Notion 或任意 Markdown 目录
- 将录音内容转成项目记录、会议纪要或行动事项

## 设计原则

### 设备无关

PlugScribe 不绑定某一个录音笔品牌。只要系统能访问录音文件，就应该尽量能够接入。

### 本地优先

录音是高敏感数据。默认优先使用本地模型；使用云端服务时必须让用户清楚知道音频或文本去了哪里。

### 设备只读

转录可以失败，录音不能凭空消失。PlugScribe 不删除、移动或改名设备原件，只在本地副本完成哈希校验后给出安全导入结论；用户如何清理设备不属于软件职责。

### 可重试

网络失败、设备断开、模型异常都不应导致用户重新开始。每个录音都应有明确的处理状态。

### 文件优先

输出应该是用户真正拥有的普通文件，而不是只能留在某个服务里的数据库记录。

### 少打扰

PlugScribe 应该常驻后台，只有在发现异常、需要选择策略或处理完成时通知用户。

## 转录服务与长录音切片

设置页的“转录服务”是单选：本机 Whisper、MiniMax 官方 API 或私有 stt-hub（WhisperX）。stt-hub 不再作为 MiniMax 的一个并列子选项展示；代码内部仍复用 MiniMax 兼容协议适配器，但这不代表两个服务会同时运行。远程服务的 API Key 只填写本机文件路径，PlugScribe 每次请求时读取，不会写入 `config.json`。

MiniMax 官方服务的设置区提供“查看 API 余额（MiniMax 控制台）”入口。当前公开 API 文档只定义了 Token Plan 的 `token_plan/remains` 查询，不提供用标准 Open Platform API Key 读取现金余额的公开接口；因此 PlugScribe 不会把 Token Plan 套餐窗口误标成 API 余额。标准 API Key 的余额请在 MiniMax 控制台的 Billing/Balance 页面查看。

长录音处理放在“服务高级设置”中，默认收起，并且每个远程 provider 各自保存一套参数：静默感知/固定时长、单段时长、上下文重叠、静音阈值和最短静音。它们不是全局参数，因为不同服务对上下文长度、边界和说话人连续性的敏感度不同。当前实测默认值是：MiniMax 官方 API 使用 `240 秒 + 静默感知 + 8 秒重叠`；私有 stt-hub（WhisperX）使用 `120 秒 + 静默感知 + 2 秒重叠`。默认先用 FFmpeg/ffprobe 找到接近目标长度的自然停顿，再保留上下文重叠，最后合并重叠窗口产生的重复片段。

“跳过长静默”是独立的共享预处理，MiniMax、STT Hub 和本机 Whisper 都能启用，默认开启；即使使用固定切片也会生效。默认将连续 5 秒以上、低于 −35 dB 的区间视为静默，语音两端保留 0.3 秒，结果时间戳仍对应原录音。轻声录音可以调低设置页的静默阈值或关闭跳过。它是音量检测，不是语义级 VAD，持续背景噪声不会保证被过滤。安装包缺少 `silencedetect` 时会使用随包 FFmpeg 解码 WAV 并在本地扫描；检测失败会停止任务，不会悄悄上传整段音频。

远程分片成功后原子保存到应用数据目录的 `transcription-chunks`，失败“重试”或重启会复用已完成分片；缓存按实际音频、原时间位置、服务地址、模型和语言隔离。“重新转录”会开始新的缓存批次，之后的重试仍可续传。旧版本已经成功请求、但未保存下来的片段无法追回；请求已在服务端成功但响应未收到的情况，也无法保证不重复计费。结果的 `processing` 包含静默跳过时长、计划音频时长、缓存分片数和请求分片数。

这两套默认值来自同一录音的 provider 对照实验，而不是把一个 provider 的经验套给另一个：MiniMax 官方在 240/静音/8 下的全局说话人一致性约为 `96.69%`，120/静音/2 基线约为 `66.73%`；去标点文字 CER 从 `17.18%` 降到 `15.79%`。stt-hub 则在 240/静音/8 下文字 CER 从基线 `15.34%` 变为 `15.82%`、说话人一致性降至约 `54.48%`，因此保留 120/静音/2 基线。指标是针对当前 benchmark 的工程选型依据，不保证所有录音都能达到同样数值。

可输出 Markdown、TXT 和 SRT，并分别控制时间戳和说话人显示。MiniMax 的 `verbose_json` 结果会保留句级时间戳和说话人信息。

长录音的说话人标签会在分段重叠窗口中做跨段对齐，避免每次接口请求重新编号导致 `SPEAKER_00`/`SPEAKER_01` 交换。若选择的是私有 `stt-hub` 路由，界面会明确显示其实际 WhisperX 后端；这不是本机 `whisper-cli`。

已完成任务可以点击“重新转录”。典型流程是：在设置中选择目标转录服务并调整其设置，保存并等待设置应用完成，再对目标任务点击“重新转录”。失败任务使用“重试”；重新转录会绕过旧结果缓存，并保留旧的内部 JSON 结果。

## 基准测试

可以用同一份 `transcript.json` 对照 TXT/SRT 参考文件，分别查看文字准确度、分段边界、标点和说话人信息：

```bash
python3 -m plugscribe benchmark \
  --audio /path/to/audio.mp3 \
  --hypothesis /path/to/transcript.json \
  --reference-txt /path/to/reference.txt \
  --reference-srt /path/to/reference.srt \
  --output artifacts/benchmarks/report.json
```

报告把 TXT、SRT 的 CER 分开计算；SRT 负责时间边界和说话人对照，不把断句差异混进模型文字准确度。当前真实短音频的对比记录已归档到 [`docs/archive/2026-09-21-before-library-redesign/M3_BENCHMARK.md`](docs/archive/2026-09-21-before-library-redesign/M3_BENCHMARK.md)，本次长录音的 provider 参数实验见 [`artifacts/benchmarks/2026-09-16_f37384498fd3-provider-parameters.md`](artifacts/benchmarks/2026-09-16_f37384498fd3-provider-parameters.md)。

## 处理状态

每个录音可以经历以下状态：

```text
discovered → waiting_stable → importing → imported
                                           ↓
                                    transcribing → exporting → completed
                                                                  ↓
                                                        AI 标题（独立后处理）
```

任何失败都进入 `failed`，保留原文件并允许重试。

## 可能的技术方向

第一版可以优先采用桌面应用形态：

- macOS：菜单栏应用或后台常驻应用
- 后续：Windows、Linux 和移动端
- 音频处理：FFmpeg
- 本地转录：Whisper、whisper.cpp 或 faster-whisper
- 输出：Markdown、TXT、JSON、SRT / VTT
- 状态记录：本地 SQLite 或轻量 JSON 数据

具体技术栈暂不锁定，先用一支真实录音笔验证文件接入和完整闭环。

## 相关参考

PlugScribe 的差异化重点是设备接入和自动善后。以下项目提供了相邻能力，可作为实现参考：

- [macwhisper-mcp-server](https://github.com/docdyhr/macwhisper-mcp-server)：文件夹监听、自动转录和 whisper.cpp 引擎。
- [voicememowhisper](https://github.com/xyb/voicememowhisper)：录音监听、归档、状态管理和可选清理。
- [whisper-transcriber](https://github.com/elblanco2/whisper-transcriber)：watch folder 和批量音频转录。
- [Audio-Transcriber-STT](https://github.com/Mats2208/Audio-Transcriber-STT)：转录、AI 笔记、搜索和导出。

## M1 原型使用

当前已实现 PRD 中的 M1 本地目录原型。它会保留来源目录中的原件，把通过校验的副本放进应用数据目录，再用本地 `whisper-cli` 转录并在输出目录生成结果。首次启动会处理来源目录中已有的 WAV、MP3、M4A 文件；本版不会自动删除或移动原件。

### 准备环境

需要 Python 3.11+、FFmpeg、whisper.cpp 的 `whisper-cli` 和一个本地 Whisper 模型。先复制示例配置并填写路径：

```sh
python3 -m pip install -e .
python3 -m plugscribe init config.json
```

`init` 会生成一份示例配置；如果直接复制 `config.example.json`，请手动把 `model_path` 改成实际存在的模型文件。配置至少包含：

```json
{
  "source_dir": "/Volumes/录音笔/RECORD",
  "output_dir": "~/Documents/PlugScribe",
  "app_data_dir": "~/Library/Application Support/PlugScribe",
  "model_path": "~/Models/ggml-large-v3-turbo.bin",
  "language": "zh"
}
```

默认的 MiniMax endpoint profile 是 `minimax`，并始终要求 HTTPS。若使用已明确配置的私有/Tailscale stt-hub endpoint，旧版配置仍需保留 `transcription_provider: "minimax"`，并同时设置 profile、endpoint 和本地 client token 文件；这是兼容旧配置文件的内部表示，设置页只让用户选择一个实际服务，不会要求同时选择 MiniMax 和 stt-hub：

```json
{
  "transcription_provider": "minimax",
  "minimax_endpoint_profile": "stt-hub",
  "minimax_endpoint": "http://100.74.232.3:8188/v1/speech_to_text",
  "minimax_api_key_file": "",
  "stt_hub_api_key_file": "~/Library/Application Support/PlugScribe/stt-hub.token",
  "minimax_model": "asr-1.0",
  "stt_hub_chunk_seconds": 120,
  "stt_hub_chunking": "silence",
  "stt_hub_overlap_seconds": 2,
  "stt_hub_silence_threshold_db": -35,
  "stt_hub_silence_duration": 0.45
}
```

stt-hub profile 只接受私网、Tailscale（`100.64.0.0/10` 或 `.ts.net`）和本机地址；HTTP 不会对公网地址放行。为兼容 stt-hub Worker，profile 下的 `asr-1.0` 仅在请求线上映射为 `whisperx-large-v3`，真实 MiniMax profile 的模型语义不变。

启动持续扫描：

```sh
python3 -m plugscribe run --config config.json
```

开发和验证时可只扫描一次；查看任务阶段或手动重试：

```sh
python3 -m plugscribe scan --config config.json                         # 扫描全部已有录音
python3 -m plugscribe scan --config config.json --file /path/to/audio.mp3 # 只验证一条
python3 -m plugscribe status --config config.json
python3 -m plugscribe retry --config config.json                 # 重试全部失败任务
python3 -m plugscribe retry --config config.json TASK_ID         # 重试一个任务
python3 -m plugscribe ui --config config.json                    # 启动本地状态界面
python3 -m plugscribe app --config config.json                   # M2 Beta：后台处理 + 操作界面单入口
```

M2 Beta 推荐使用 `app` 单入口。首次使用时即使配置文件不存在，也会打开设置页；预检通过后才保存配置并启动后台 worker。之后 Dashboard 可以查看设备、来源文件、批次、转录中的任务和结果，并执行立即扫描、重试、打开 Markdown/输出目录、设置预检和登录时启动。浏览器关闭不会停止后台处理；应用本身按 Ctrl-C 退出。

每条录音的结果目录类似：

```text
<output_dir>/2026-09-03_<内容 ID 短码>/
  original.wav
  transcript.json
  transcript.md
```

应用数据库、导入副本、结构化结果和临时处理文件位于 `app_data_dir`，转录不依赖设备持续连接。`transcript.md` 中的时间戳是分段时间戳，不承诺词级精度。

运行自动测试：

```sh
python3 -m unittest discover -s tests -v
```

新界面位于 `frontend/`，使用 React、TypeScript、Vite、Tailwind CSS 和 shadcn/ui。生产构建直接写入 `plugscribe/static/`，继续由本地 Python 服务提供：

```sh
cd frontend
npm install
npm run lint
npm run build
```

历史验收结论见归档中的 [`M1_ACCEPTANCE.md`](docs/archive/2026-09-21-before-library-redesign/M1_ACCEPTANCE.md) 和 [`M2_ACCEPTANCE.md`](docs/archive/2026-09-21-before-library-redesign/M2_ACCEPTANCE.md)。

## 当前状态

M1/M2 的可靠导入与日常可用 Beta 已完成验收。M4「录音库、主题标题与界面重构」的第一轮实现已落地。

当前已经完成：

- 明确产品本质：普通录音设备的 AI 后处理层
- 确定暂定名称：PlugScribe
- 创建项目目录
- 完成初步竞品和开源项目调查
- 形成 MVP 流程、设备只读和安全导入原则
- 完成 M1 本地目录原型、自动测试和验收记录
- 完成 M2 Beta 单入口应用服务、设置预检、Dashboard 操作、批次记录和通知幂等基础能力
- 完成统一录音库 API、多来源与跨设备内容去重、来源追溯和批次安全状态
- 完成 React/shadcn 录音库、设备来源筛选、详情面板和独立设置页面
- 完成 DeepSeek 主题标题、手工标题保护和 PlugScribe 独立 Keychain 凭据边界
- 使用 Sony ICD-PX470 完成一轮真实导入：18 条校验通过（16 条去重、2 条新增），两条新增录音完成本机转录与 DeepSeek 主题生成

后续仍需：

- 在真实多台录音设备上完成长时间插拔、断连与跨设备重复录音验收
- 继续扩大真实录音标题质量评测，覆盖短语音与多主题长录音
- 菜单栏原生入口和更完整的 macOS 登录项运行态展示

## 下一步

下一步按 [`macOS 内测发行与验收`](docs/product/MACOS_BETA.md)推进真实用户验证。[`Swift macOS 计划`](docs/product/SWIFT_MACOS_PLAN.md)暂缓，待内测反馈证明收益后再决策。远期 [`PlugScribe Hub`](docs/product/HUB_VISION.md)承载 NAS 统一归档、AI 索引与 MCP；设备文件删除始终不属于 PlugScribe 的功能范围。

## 名称

**PlugScribe**

中文表达：**插即成稿**

核心口号：

> 插上录音设备，稿子自己出来。
