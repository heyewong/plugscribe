# 下一版 macOS 公开内测发布门槛

状态：beta.2 发布候选门槛已通过（2026-09-22）；上一公开标签为 `v0.1.0-beta.1`。本文件仍保留公开测试的已知限制，不把签名、公证或未做的跨设备覆盖写成已完成。

## beta.1 的已知差距（2026-09-22 核对）

1. 安装包启动器执行 `plugscribe app --open`，界面在外部浏览器中。现有退出 API 能停止本地服务，但窗口、Dock、菜单与后台进程还不是一个完整的桌面应用生命周期。
2. MiniMax 官方转录要求选择一个本地纯文本 API Key 文件。用户无法直接在设置中输入并保存 Key；这与 DeepSeek 标题服务已使用 PlugScribe 自有 Keychain 的心智不一致。
3. 本机 Whisper 默认配置指向 `~/Models/ggml-base.bin`，但当前安装包不附带模型、`whisper-cli`、FFmpeg/ffprobe，也没有完整的图形化安装路径。全新 Mac 不能只靠安装包直接完成本机转录。

## 发布门槛

### 1. 桌面应用与真正退出

- 双击 `.app` 打开 PlugScribe 自己的 macOS 窗口；主要流程不启动外部浏览器。允许以原生 WKWebView 薄壳承载现有 React 页面，不要求本阶段重写 SwiftUI。
- 关闭窗口只是关闭界面，后台可继续发现和转录录音；必须保留清楚可见的 macOS 菜单栏入口，展示空闲/处理中状态，提供“打开录音库”和“退出 PlugScribe”。不能留下无入口的后台实例。
- 菜单栏必须使用与应用图标同源、清晰可辨的非文字图标；实际检查 Retina/普通缩放与系统浅色/深色菜单栏。文字标签和通用临时符号均不能作为最终图标。
- 显式“退出 PlugScribe”才是真正退出：空闲时立即退出；正在导入或转录时提示三种选择——“停止并退出”（确认后尽快安全中止）、“继续后台运行”（本次不退出，窗口可关闭）、“取消”。不要把“退出”暗中解释成等待数十分钟转录完成。已经完整复制的录音和任务状态保留，下次启动可重新处理；不承诺从音频中间精确断点续转。确认退出后，应用进程、worker 与本地监听端口确实结束。
- 重复双击只唤起已有窗口，不能产生第二个 worker、第二个端口或重复转录。设备卷可正常弹出。

### 2. MiniMax 凭据

- 设置页直接输入、更新、清除 MiniMax 官方 API Key，并显示“未配置/已配置”；不显示已保存的明文。
- Key 存在 PlugScribe 专属 macOS Keychain，不能进入 `config.json`、日志、诊断输出、安装包或发布物。转录请求从该凭据读取。
- 旧版 `minimax_api_key_file` 需要受控兼容或一次性迁移说明；绝不在未告知用户时删除旧文件。私有 stt-hub 的 Token 与 MiniMax 官方 Key 保持独立。
- 无 Key、Keychain 不可用、无效 Key 和更换 Key 时，界面给出清楚的恢复动作。测试使用假凭据与模拟 API，真实 Key 不进入仓库。
- 设置页切换到 MiniMax 后，窗口重新聚焦、状态刷新、填写 Key 等操作不得把尚未保存的选择弹回本机 Whisper；保存失败须明确报错并保留用户输入，保存成功后重启仍保持 MiniMax。

### 3. 全新 Mac 的本机转录

- 首次启动把本机转录依赖状态说清楚：工具、模型、所需空间、获取来源、网络与可能耗时；未就绪时不得显示为“可转录”。
- 提供无需命令行即可完成的路径：受控的应用内安装/下载向导，或由应用明确管理的随包工具与模型。模型来源、许可、大小和校验可追溯；下载可失败重试，不能把半下载文件当成可用模型。
- 完成后从界面使用一段测试音频实际走通 FFmpeg 解码、`whisper-cli` 推理、结果入库。无模型/空间不足/网络中断/权限错误均有可操作反馈。
- 本机方案和 MiniMax 云端方案可分别独立设置；选择云端不应要求先安装本地模型。安装包大小或首次下载成本须在下载页明确披露。
- 随包音频工具必须可脱离 Homebrew 运行，并核对二进制构建选项与再分发许可；不得直接把开发机启用 GPL 组件的 FFmpeg 当作闭源 beta 安装包依赖。附带第三方许可与可复现的构建来源。

## 发行验收

1. 在隔离的新 macOS 用户账户或等价干净环境中，从 DMG 拖入应用程序，首次打开，不借助源码、终端、Homebrew、个人已有模型、pi agent 或开发者配置。
2. 本机路径：从界面完成依赖准备，导入测试 WAV/MP3，至少用一段中文语音得到可查看的转录；不能只用英文样本证明中文用户场景。云端路径：输入自己的 MiniMax Key，重启应用后仍为“已配置”，模拟/受控调用成功。
3. 窗口关闭、应用菜单与菜单栏退出、处理中退出确认、重新启动、设备重新插拔均实测；设置页不保留旧浏览器版的退出入口。确认退出后进程与端口消失，录音库不丢、任务不重做。
4. 自动测试、前端构建、应用包/DMG 审计、无密钥混包检查、安装升级保库检查全部通过；未覆盖 `v0.1.0-beta.1` 发布物。

## beta.2 实际验收记录（2026-09-22）

- Python 自动测试：94 项通过，2 项因当前测试沙箱禁止本地监听而跳过；没有失败项。
- 前端生产构建与架构检查：`npm run architecture:check`、`npm run build` 通过，页面包含 `/plugscribe` 与 `/plugscribe/download`。
- 发行物：正式 `release_self_use.py` 流程生成 unsigned arm64 DMG；`hdiutil verify`、Python/CLI smoke、Mach-O 依赖、源码/录音/配置/凭据混包审计通过。包内 `whisper-cli`、FFmpeg、ffprobe 均为 arm64，并附许可清单；Whisper 模型仍由设置页首次下载并校验。
- 本机安装候选：`/Applications/PlugScribe.app` 的 `PlugScribeReleaseVersion` 为 `0.1.0-beta.2`，启动器为 arm64；与正式候选启动器一致。已有录音库保持可读，详情页可见 MiniMax 说话人分段。
- 公开边界：仅发布 macOS Apple Silicon unsigned DMG；不发布源码包、录音、Keychain 内容或本机配置。没有 Developer ID 签名/公证；首次打开仍可能需要用户在系统设置中确认。
- 未声明项：尚未把签名、公证、Intel Mac、全新用户的真实云端调用或自动更新当作 beta.2 能力；公开测试反馈仍需继续收集。

参考：[Apple WKWebView](https://developer.apple.com/documentation/WebKit/WKWebView)、[Apple 应用退出生命周期](https://developer.apple.com/documentation/appkit/nsapplication/terminatereply)、[whisper.cpp 模型获取说明](https://github.com/ggml-org/whisper.cpp/blob/master/models/README.md)。
