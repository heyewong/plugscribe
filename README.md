# PlugScribe

> **把传统录音笔变成AI录音卡。**

PlugScribe 是面向传统录音设备的本地优先 AI 音频后处理工具。它不要求你换一支 AI 录音笔，也不修改原有硬件：只要设备能通过 USB、OTG 或文件夹导出音频，插上电脑，剩下的导入、去重、转录、说话人分段和归档都会自动完成。

[![CI](https://github.com/heyewong/plugscribe/actions/workflows/ci.yml/badge.svg)](https://github.com/heyewong/plugscribe/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/heyewong/plugscribe?include_prereleases&label=release)](https://github.com/heyewong/plugscribe/releases)
[![License](https://img.shields.io/github/license/heyewong/plugscribe.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Windows-2d3339)](#下载)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776ab)](pyproject.toml)

![PlugScribe 工作流程](assets/plugscribe-workflow.svg)

## 为什么做 PlugScribe

普通数字录音笔音质好、续航长、按键盲操顺手，但录音结束后的整理很痛苦：插电脑、找目录、拷贝、上传、等转录、下载文稿、改名归档。每一步都不难，重复几十次之后，人就会放弃整理。

PlugScribe 把这串动作压缩成一句话：

> 插入设备，等待结果。

## 四步完成

1. **插入录音笔**：支持 USB 大容量存储、OTG 导出或普通文件夹来源。
2. **自动发现并安全导入**：等待文件写入稳定，复制到本地库并做 SHA-256 校验；内容哈希去重，反复插拔不会重复转录。
3. **转录与说话人分段**：本机 Whisper、MiniMax 官方 API 或私有 STT Hub；长录音自动切片，并跨分片对齐说话人。
4. **生成你真正拥有的笔记**：本地 Markdown、TXT、SRT，可直接放进 Obsidian、Logseq 或任意知识库。

安全导入在后台自动完成。PlugScribe 对录音设备**始终只读**：不删除、不移动、不重命名原件；只有本地副本完整落盘并通过校验后，界面才提示可以断开设备。

## 核心特性

### 设备只读与可验证的安全导入

转录可以失败，原始录音不能丢。软件内没有“删除设备文件”按钮，也不会自动清理设备。文件大小和修改时间稳定后才开始处理，避免读取半个录音；导入后按内容哈希去重，跨设备、跨次插拔都只处理一次。

### 为长录音打磨的切片与说话人对齐

数小时的会议、讲座和访谈会被切成适合模型处理的片段：

- 用 FFmpeg 在接近目标长度的自然停顿处切片，而不是硬切。
- 保留上下文重叠，合并时去掉重复内容，并映射回原始时间轴。
- 跨分片对齐 `SPEAKER_00` / `SPEAKER_01`，避免每请求一次就重新编号。
- 默认跳过连续 5 秒以上的低音量静默，省费用也省等待，时间戳仍对应原录音。
- 已完成分片原子保存；网络中断后重试会复用成功分片，不重复处理。

参数按 provider 分别保存：MiniMax 默认 `240 秒 + 静默感知 + 8 秒重叠`，STT Hub 默认 `120 秒 + 静默感知 + 2 秒重叠`。选择依据和完整数据见 [`docs/benchmark.md`](docs/benchmark.md)。

### 本地优先，也可接入云端

- **本机 Whisper（macOS）**：内置 `whisper.cpp` 运行路径，敏感会议和私人记录不离开电脑。
- **MiniMax 官方 API（macOS / Windows）**：无需本地显卡，适合长录音和批量处理。
- **私有 STT Hub / WhisperX（macOS / Windows）**：面向自建服务和小团队内网部署。
- **本机说话人分离（macOS）**：可选声纹档案，让常出现的说话人自动带上名字。

API Key 和 Token 通过系统钥匙串或本地文件读取，不写入明文配置，也不会进入仓库。

### 输出是普通文件

每条录音生成独立目录，包含原件副本、结构化转录和可编辑文稿。可以控制是否输出时间戳和说话人，也可以对已完成任务“重新转录”。可选的 DeepSeek 主题标题只发送转录文字，不发送音频；标题失败不影响转录。

```text
<输出目录>/2026-09-03_<内容 ID 短码>/
  original.wav
  transcript.json
  transcript.md
```

## 下载

当前公开测试版为 `0.1.0-beta.11`，前往 [Releases](https://github.com/heyewong/plugscribe/releases) 下载。GitHub Release 与 [官方下载站](https://0ma.ai/plugscribe/download) 发布同一批安装包，SHA-256 一致。

| 平台 | 架构 | 可用转录引擎 |
| --- | --- | --- |
| macOS | Apple Silicon（M1–M4） | 本机 Whisper、MiniMax、STT Hub |
| macOS | Intel | 本机 Whisper、MiniMax、STT Hub |
| Windows | x64 | MiniMax、STT Hub |

Windows 版暂不内置本地 Whisper / CUDA 引擎。安装包尚未做代码签名，系统可能显示安全提示。

应用内可在“稳定版”和“测试版”之间切换。测试版会同时检查更高的正式版，安装完成后自动转正；更新包下载并校验后交给系统安装向导，不做静默替换。细节见 [`docs/product/UPDATE_MANIFEST.md`](docs/product/UPDATE_MANIFEST.md)。

## 快速开始（源码 / CLI）

需要 Python 3.11+ 与 [FFmpeg](https://ffmpeg.org)。使用本机 Whisper 时还需要 `whisper-cli` 和 GGML 模型；桌面安装包已自带可用的本地运行环境。

```bash
git clone https://github.com/heyewong/plugscribe.git
cd plugscribe
python3 -m pip install -e .

python3 -m plugscribe init config.json
```

编辑 `config.json`，至少填写录音来源、输出目录和模型路径：

```json
{
  "source_dir": "/Volumes/录音笔/RECORD",
  "output_dir": "~/Documents/PlugScribe",
  "app_data_dir": "~/Library/Application Support/PlugScribe",
  "model_path": "~/Models/ggml-large-v3-turbo.bin",
  "language": "zh"
}
```

启动桌面单入口（推荐）或后台监听：

```bash
python3 -m plugscribe app --config config.json
python3 -m plugscribe run --config config.json
```

常用命令：

```bash
python3 -m plugscribe scan --config config.json
python3 -m plugscribe status --config config.json
python3 -m plugscribe retry --config config.json
python3 -m plugscribe benchmark --help
```

首次运行 `app` 时即使配置文件不存在，也会打开设置页；完成预检后才会保存并启动后台 worker。详细配置项见 [`config.example.json`](config.example.json)。

## 基准数据

同一段真实中文录音上的 provider 对照显示，MiniMax 在 `240 秒 + 静默感知 + 8 秒重叠` 下把跨分片说话人全局一致性从 `66.73%` 提升到 `96.69%`，文字 CER 为 `15.79%`；STT Hub 则在 `120 秒 + 2 秒重叠` 下保持更好的文字与说话人平衡。这些是工程选型依据，不保证所有录音都能达到同样数值。

完整表格、指标定义与复现命令见 [`docs/benchmark.md`](docs/benchmark.md)。

## 开发

```bash
python3 -m unittest discover -s tests -v

cd frontend
npm ci
npm run lint
npm run build
```

仓库结构：

- `plugscribe/`：Python 后端、扫描导入、转录适配、录音库与本地服务。
- `frontend/`：React + TypeScript + Vite 桌面界面。
- `packaging/`：macOS DMG 与 Windows 安装器构建脚本。
- `docs/`：产品说明、基准数据、版本规范和历史验收记录。

版本与发布约定见 [`docs/VERSIONING.md`](docs/VERSIONING.md)。提交前请阅读 [`CONTRIBUTING.md`](CONTRIBUTING.md)；安全问题请按 [`SECURITY.md`](SECURITY.md) 私下报告，不要公开真实录音、API Key 或 Token。

## 路线图

- [x] USB 存储设备自动发现、文件稳定性校验与哈希安全导入
- [x] 本机 `whisper.cpp`、MiniMax 与私有 STT Hub 转录
- [x] 长录音静音跳过、自然停顿切片、断点续传与跨段说话人对齐
- [x] 本机说话人分离与声纹档案
- [x] macOS / Windows 桌面公测
- [ ] 中文专有名词自定义词典
- [ ] 结构化会议纪要、行动待办与大纲模板
- [ ] PlugScribe Hub（NAS）与移动端 OTG 伴侣

## 致谢

PlugScribe 在设计过程中参考了 [macwhisper-mcp-server](https://github.com/docdyhr/macwhisper-mcp-server)、[voicememowhisper](https://github.com/xyb/voicememowhisper)、[whisper-transcriber](https://github.com/elblanco2/whisper-transcriber) 和 [Audio-Transcriber-STT](https://github.com/Mats2208/Audio-Transcriber-STT) 等相邻项目。第三方组件与许可证见 [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

## 许可证

本项目基于 [Apache License 2.0](LICENSE) 发布，版权归 `heyewong` 所有，由 PlugScribe contributors 共同维护。你可以自由使用、修改和分发，请保留 [`NOTICE`](NOTICE) 中的署名与第三方声明。
