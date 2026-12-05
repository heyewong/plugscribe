# PlugScribe

> **把普通 USB 录音笔变成 AI 录音卡。**

[**English**](README.md) | **简体中文**

[![CI](https://github.com/heyewong/plugscribe/actions/workflows/ci.yml/badge.svg)](https://github.com/heyewong/plugscribe/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/heyewong/plugscribe?include_prereleases&label=release)](https://github.com/heyewong/plugscribe/releases)
[![License](https://img.shields.io/github/license/heyewong/plugscribe.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-macOS%20%7C%20Windows-2d3339)](#下载)

<p align="center">
  <a href="https://0ma.ai/plugscribe/download"><img src="https://img.shields.io/badge/Download-macOS-111827?style=for-the-badge&logo=apple&logoColor=white" alt="Download for macOS"></a>
  <a href="https://0ma.ai/plugscribe/download"><img src="https://img.shields.io/badge/Download-Windows-2563eb?style=for-the-badge&logo=windows&logoColor=white" alt="Download for Windows"></a>
</p>

![PlugScribe — 把普通 USB 录音笔变成 AI 录音卡](assets/social-preview.png)

PlugScribe 是面向普通 USB 录音设备的本地优先 AI 音频后处理工具。它不要求你换一支 AI 录音笔，也不修改原有硬件：只要设备能通过 USB、OTG 或文件夹导出音频，插上电脑，剩下的导入、去重、转录、说话人分段和归档都会自动完成。

![PlugScribe 录音库演示](assets/readme/recording-library-preview-zh.gif)

## 为什么做 PlugScribe

普通数字录音笔音质好、续航长、按键盲操顺手，但录音结束后的整理很痛苦：插电脑、找目录、拷贝、上传、等转录、下载文稿、改名归档。每一步都不难，重复几十次之后，人就会放弃整理。

PlugScribe 把这串动作压缩成一句话：

> 插入设备，等待结果。

## 核心特性与工程亮点

- **零点击自动同步：** 插上录音笔，等结果就行——不用点“导入”，也不用自己记哪些已经处理过。内容哈希去重会自动跳过已转录文件，同时保留经过校验的本地备份；即使你之后清空录音笔，本地副本仍然安全。
- **一键说话人记忆：** 在任意一份转录里给说话人命名一次并点击“记住”，PlugScribe 会保存本地声纹，之后所有录音都会自动用这个名字标注。
- **本地优先隐私：** macOS 可用 `whisper.cpp` 完全离线运行 Whisper，敏感会议不出本机；也可在 macOS / Windows 接入 MiniMax 或自建 STT Hub。
- **为长录音而生：** 静默跳过、自然停顿切片、跨分片说话人分离（`SPEAKER_00` / 声纹匹配），让 3 小时会议也保持准确一致。
- **普通文件，永远属于你：** 直接输出 `Markdown`、`TXT`、`SRT` 到本地文件夹，适配 Obsidian、Logseq 或任意 PKM 工作流。

## PlugScribe vs. 专有 AI 录音卡

| 维度 | 普通录音笔 + PlugScribe | 专有 AI 录音卡 |
| --- | --- | --- |
| **硬件成本** | **额外 $0**：继续使用你已有的 USB / OTG 录音笔 | 需要购买专用硬件 |
| **持续费用** | **免费开源**，只为可选的 API 用量付费 | 通常依赖持续的 SaaS 订阅 |
| **隐私与处理** | **可选 100% 本地处理**（macOS `whisper.cpp`），也可接入自己的 API | 以云端工作流为主 |
| **数据归属** | 普通 `Markdown`、`TXT`、`SRT` 文件，直接存在你的磁盘 | 往往绑定厂商配套 App |
| **导入流程** | **零点击自动同步**，内容哈希去重 | 依赖厂商配套 App 的同步流程 |

## 四步完成

1. **插入录音笔**：支持 USB 大容量存储、OTG 导出或普通文件夹来源。
2. **自动发现并导入**：等待文件写入稳定，复制到本地库并做 SHA-256 校验；内容哈希去重，反复插拔不会重复转录。
3. **转录与说话人分段**：本机 Whisper、MiniMax 官方 API 或私有 STT Hub；长录音自动切片，并跨分片对齐说话人。
4. **生成你真正拥有的笔记**：本地 Markdown、TXT、SRT，可直接放进 Obsidian、Logseq 或任意知识库。

导入在后台自动完成：文件写入稳定后才开始处理，复制到本地库并做 SHA-256 校验；只有本地副本完整落盘并通过校验后，界面才提示可以断开设备。

## 你会得到什么

```text
<输出目录>/2026-09-03_<内容 ID 短码>/
  original.wav       # 经过校验的原始音频副本
  transcript.json    # 结构化时间戳与说话人分段
  transcript.md      # 可直接进入知识库的 Markdown
```

每条录音生成独立目录，包含原件副本、结构化转录和可编辑文稿。可以控制是否输出时间戳和说话人，也可以对已完成任务“重新转录”。可选的 DeepSeek 主题标题只发送转录文字，不发送音频；标题失败不影响转录。

## 工程实现（Under the Hood）

- **停顿感知切片与静默跳过：** 数小时录音通过 FFmpeg 在自然停顿处切片并保留上下文重叠（不会切断单词），同时跳过超过 5 秒的低音量静默，节省处理时间和 API token。
- **跨分片说话人分离与本地声纹：** 在数小时的分片间保持 `SPEAKER_00` / `SPEAKER_01` 一致（在真实中文测试音频上把一致性从 **66.73% → 96.69%**）。macOS 上，已登记的说话人会作为本地声纹档案保存在设置中，用于自动匹配姓名——没有任何生物特征数据离开你的 Mac。
- **原子化崩溃恢复：** 已完成的分片会原子缓存——网络中途断开后重试，会从断点继续，不重复处理。
- **零明文密钥：** API Key 和 Token 存放在系统钥匙串或本地凭据文件中，绝不写入明文配置。

参数按 provider 分别保存：MiniMax 默认 `240 秒 + 静默感知 + 8 秒重叠`，STT Hub 默认 `120 秒 + 静默感知 + 2 秒重叠`。选择依据和完整数据见 [`docs/benchmark.md`](docs/benchmark.md)。

![跨分片说话人一致性：66.73% → 96.69%](assets/readme/speaker-consistency.svg)

## 下载

前往 [Releases](https://github.com/heyewong/plugscribe/releases) 或 [官方下载页](https://0ma.ai/plugscribe/download) 获取最新公开测试版。GitHub Release 与官方下载页发布同一批安装包，SHA-256 一致。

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
