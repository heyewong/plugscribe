# PlugScribe

> 插上录音设备，稿子自己出来。

PlugScribe 是一个面向普通录音设备的 AI 后处理工具。

它不要求用户购买新的 AI 录音笔，也不修改原有硬件。只要录音笔能够通过 USB、手机 OTG、蓝牙、Wi-Fi 或文件导出提供录音文件，PlugScribe 就负责把后面的流程自动完成：导入、转录、整理、输出，以及安全清理原始录音。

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
安全归档或清理原始录音
```

## 要解决的问题

普通录音笔本身可以很好地完成“录音”，但录音结束后往往还要经历一串手动操作：

1. 把录音笔插入电脑。
2. 找到录音目录。
3. 复制或上传音频文件。
4. 打开转录网站或本地工具。
5. 等待转录完成。
6. 下载并整理结果文件。
7. 确认结果无误后删除原始录音。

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

### 5. 安全清理

只有当转录结果已经成功写入并通过校验后，才允许处理原始录音。

用户可以选择：

- 保留原始录音
- 备份到电脑后删除设备文件
- 移动到设备的 `_processed` 目录
- 手动确认后删除
- 成功后自动删除

默认策略应该是可恢复、可重试，而不是直接硬删除。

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
用户确认后归档或删除原文件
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
- 原文件保留、归档和删除策略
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
- 多台录音设备配置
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

### 原件优先

转录可以失败，录音不能凭空消失。任何删除动作都必须发生在结果成功保存之后，并且应该支持恢复或备份。

### 可重试

网络失败、设备断开、模型异常都不应导致用户重新开始。每个录音都应有明确的处理状态。

### 文件优先

输出应该是用户真正拥有的普通文件，而不是只能留在某个服务里的数据库记录。

### 少打扰

PlugScribe 应该常驻后台，只有在发现异常、需要选择策略或处理完成时通知用户。

## 转录工具与长录音切片

设置页可以在本机 Whisper 和 MiniMax 之间切换。MiniMax 的 API Key 只填写本机文件路径，PlugScribe 每次请求时读取，不会写入 `config.json`。

MiniMax 长录音默认使用静默感知切片：先用 FFmpeg/ffprobe 找到接近目标长度的自然停顿，再保留少量上下文重叠，最后对重叠窗口产生的重复片段做合并。也可以切换到固定时长；固定时长同样保留重叠。当前实现使用成熟的 FFmpeg 能量静音检测，不额外引入重量级神经 VAD 依赖；如果真实音频显示静音检测不足，再评估接入 Silero/WebRTC VAD。

可输出 Markdown、TXT 和 SRT，并分别控制时间戳和说话人显示。MiniMax 的 `verbose_json` 结果会保留句级时间戳和说话人信息。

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

报告把 TXT、SRT 的 CER 分开计算；SRT 负责时间边界和说话人对照，不把断句差异混进模型文字准确度。当前真实短音频的对比记录见 [`docs/product/M3_BENCHMARK.md`](docs/product/M3_BENCHMARK.md)。

## 处理状态

每个录音可以经历以下状态：

```text
discovered → waiting → imported → queued → transcribing
                                      ↓
                              summarized → exported
                                      ↓
                              archived / deleted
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

默认的 MiniMax endpoint profile 是 `minimax`，并始终要求 HTTPS。若使用已明确配置的私有/Tailscale stt-hub endpoint，保留 `transcription_provider: "minimax"`，并同时设置 profile、endpoint 和本地 client token 文件：

```json
{
  "transcription_provider": "minimax",
  "minimax_endpoint_profile": "stt-hub",
  "minimax_endpoint": "http://100.74.232.3:8188/v1/speech_to_text",
  "minimax_api_key_file": "~/Library/Application Support/PlugScribe/stt-hub.token",
  "minimax_model": "asr-1.0"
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

具体验收结论和真实设备待验证项见 [`docs/product/M1_ACCEPTANCE.md`](docs/product/M1_ACCEPTANCE.md) 和 [`docs/product/M2_ACCEPTANCE.md`](docs/product/M2_ACCEPTANCE.md)。

## 当前状态

项目已进入 M2 日常可用 Beta，当前重点是用真实设备完成多轮手动验收。

当前已经完成：

- 明确产品本质：普通录音设备的 AI 后处理层
- 确定暂定名称：PlugScribe
- 创建项目目录
- 完成初步竞品和开源项目调查
- 形成 MVP 流程和安全清理原则
- 完成 M1 本地目录原型、自动测试和验收记录
- 完成 M2 Beta 单入口应用服务、设置预检、Dashboard 操作、批次记录和通知幂等基础能力

当前尚未完成：

- 菜单栏原生入口和更完整的 macOS 登录项运行态展示
- 多轮真实设备插拔、转录质量和长时间常驻稳定性验收

## 下一步

下一步是插拔 Sony 录音笔完成 M2 手动验收，验证稳定窗口、批次通知、设备中途断开后的恢复、转录完成通知幂等、登录启动以及结果路径安全边界。原始录音删除/归档仍不在本阶段默认流程内。

## 名称

**PlugScribe**

中文表达：**插即成稿**

核心口号：

> 插上录音设备，稿子自己出来。
